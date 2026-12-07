# An unattended session is told it has memory it can write

**Dated:** 2026-11-25 · **Status:** decided and built as option (c), in `cdc0147`: the operator chose it on
2026-11-25. `driver.AUTO_MEMORY_OFF` goes into the launch environment when the session runs unattended
(`AgentSession._env`; `tests/test_unattended_memory.py`), and `templates.UNATTENDED_MEMORY_LINES` tells it so. Two parts of the
recommendation did not land: the briefing does not name the repository's memory index for the session
to `Read`, and it names no lessons directory (a note file under the launch directory, or the link). O1 is
still unmeasured, and O3 was answered yes: no operator attached is unattended too (`runs_unattended`).
The text below is the design as of 2026-11-25, before any of this was built. · **Found by:** board task
`cf-memory`, citing "brief A4" and "dogfood §5". Neither source was found in this tree or in
`~/Documents` (the inventory's own A4 is about connector tools, not memory), so the defect is
**relayed** from the task text. · **Evidence:** HEAD `a28f951` with other builds in flight. What
pptmstr does is **read** (symbols named); what Claude Code does is **read** from its documentation
(`https://code.claude.com/docs/en/memory`, fetched 2026-11-25). Nothing was run for this record:
no session was launched, and no knob below has been measured against the installed CLI.

## The property this record holds

**What a session is told about where it may write is true, and the boundary that makes an
unattended session safe is not widened to make it true.**

## The defect (relayed)

An unattended session's system prompt says its memory directory,
`~/.claude/projects/<slug>/memory/`, "already exists — write to it directly". The directory is
outside the launch directory, so pptmstr's gate refused all three writes the session tried, and
nothing it learned carried over to the next session.

## Where the memory section comes from (read)

**Claude Code's auto memory, not pptmstr.** No pptmstr source mentions a memory directory.
`AgentSession._system_prompt` passes `{"type": "preset", "preset": "claude_code", "append": ...}`,
and the append is `templates.lead_briefing` and `fences.session_prompt` only. The memory section is
part of the preset, which pptmstr does not edit and cannot remove text from.

Claude Code's documentation says:

- Auto memory "is on by default in local sessions". The directory is
  `~/.claude/projects/<project>/memory/`, where `<project>` "is derived from the git repository, so
  all worktrees and subdirectories within the same repo share one auto memory directory".
- The first 200 lines or 25KB of `MEMORY.md` "load at session start". Topic files are read on
  demand.
- Memory files are excluded from the `cleanupPeriodDays` sweep and stay until edited or deleted.
- Subagents do not load the main conversation's auto memory, except a fork.

This session's own context agrees, observed and not measured: it runs in a pptmstr worktree, and the
memory it was handed is the main checkout's (`-home-wreel-Source-pptmstr/memory/MEMORY.md`). **The
directory an unattended session is told to write is the one every later session of the repository
loads at start, attended ones and the operator's own included.**

## Why the gate refuses it (read)

Unattended means `Policy.AUTONOMOUS`. There a `Write` or `Edit` is auto-approved by `classify`, and
then `_gate_tool_use` measures it with `_escapes_write_region` against `_write_region()`, the
session's `cwd`. A target under `~/.claude/projects/` is outside it and is denied. The CLI's sandbox
does not cover the write tools, which run inside the CLI process (`Policy.AUTONOMOUS`'s comment),
so this region check is the whole boundary for them. `Bash` is bounded separately by the sandbox,
whose writable region is the cwd. The refusal is the boundary working as designed; the prompt is
what is wrong.

A session with no reviewer under `STRICT` is denied the same write by `_no_reviewer_reason`. An
attended session's write parks, and an approved write is deliberately not region-measured, so for
an attended session the advertised directory is writable with the operator's approval and the prompt
is true.

## The knobs that exist (read, not measured)

| Knob | Channel | What it does |
|---|---|---|
| `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` | environment | Auto memory off: nothing loaded, nothing advertised. |
| `autoMemoryEnabled: false` | settings, any scope | The same, as a setting. |
| `autoMemoryDirectory: "<abs or ~/ path>"` | settings: user, project, local, policy or `--settings` | Relocates the directory. Must be absolute or start with `~/`. |
| `CLAUDE_CODE_PROJECT_DIR_NAME` beside `CLAUDE_CONFIG_DIR` | environment | Renames the project directory under a different config directory. Moves transcripts too; too wide for this. |
| `_escapes_write_region` | pptmstr gate | Could admit one more directory beside `cwd`. |

pptmstr already has both channels into the CLI: `ClaudeAgentOptions.env` carries `GIT_STATUS_OFF` on
every launch, and `ClaudeAgentOptions.settings` carries the containment string. **A constraint that
is easy to miss:** `AgentSession.contained` and `session_details.is_contained` read *any* non-blank
settings string as "contained". Putting a memory key into the settings string of a session that is
not contained would make pptmstr report a sandbox that does not exist, on the card and in
`read_links`. An environment variable has no such side effect.

## The options

### (a) The gate allows the session's own memory directory

`_escapes_write_region` admits `~/.claude/projects/<slug>/memory/` as well as `cwd`.

- **It widens the boundary that gives unattended sessions their safety, into the one directory whose
  contents become system prompt.** What an unattended session writes there is loaded at the start of
  every later session in the repository, including the operator's attended ones. An unattended
  session has `WebFetch` released (`Policy.AUTONOMOUS`), so text from a fetched page can reach that
  file and from there every future session: a persistent injection path that the region check exists
  to close. A memory index is also not reviewed by anyone before it is loaded.
- The gate would have to re-derive the CLI's slug: its sanitising rule, the git-root rule shared
  across worktrees, `autoMemoryDirectory` and `CLAUDE_CODE_PROJECT_DIR_NAME`. A derivation that
  drifts from the CLI's either keeps refusing or admits the wrong directory, and nothing tells them
  apart at the gate.
- `Bash` stays denied there by the sandbox, so the session's two write routes disagree.
- What it buys: the prompt becomes true without touching the prompt, and lessons carry over.

### (b) Memory moves inside the launch directory

Set `autoMemoryDirectory` to a directory under `cwd` for an unattended launch.

- The value is per launch (an absolute path under `cwd`), so it cannot be a fixed key in
  `gate.sandbox.containment_settings`, which is a function with no parameters on purpose (its module
  docstring: a parameter invites relaxing a value at a call site). It would need a second settings
  source or a parameterised builder, and either has to keep the containment block whole
  (`_build_settings_value` assigns `sandbox`, it does not merge).
- It is only safe on contained launches, because of the "any non-blank settings string is contained"
  reading above. Every unattended launch is contained today (`requires_containment`), so this holds,
  but it couples a memory setting to the containment string.
- The directory lands in the working tree: untracked files in `git status` unless excluded, one
  `git add -A` from being committed, per worktree rather than per repository, and deleted with a
  pptmstr worktree.
- The injection path is narrowed, not closed: a later session launched in the same directory, an
  attended relaunch included, loads what the unattended one wrote.
- Unmeasured: whether the CLI creates a relocated directory itself (the prompt says it "already
  exists"), and whether a `.claude/` location under `cwd` interacts with the sandbox's protected
  `.claude/**` paths for `Bash`.
- What it buys: the prompt is true, the boundary is unchanged, lessons carry over within that
  directory.

### (c) Unattended prompts drop the memory section and name a lessons directory inside the launch directory

Set `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` in `env` for an unattended launch, so the preset carries no
memory section. Add one paragraph to the unattended branch of `lead_briefing` naming a lessons
directory under `cwd` and saying that nothing written there is loaded automatically; the operator
promotes what is worth keeping.

- **Costs the operator's memory as context.** The unattended session no longer starts with the
  repository's `MEMORY.md`, which today it does get (it can read it; it cannot write it). That can be
  given back without the write: the paragraph can name the index's path for the session to `Read`,
  which `AUTONOMOUS` already admits. That path is the slug derivation from (a) again, but a wrong
  path costs a failed read and not a widened write.
- Lessons do not carry over on their own. That is the point: a person reads them before they become
  anyone's prompt, which is this repository's stance on automation.
- The lessons directory has (b)'s working-tree costs (untracked, per worktree, deleted with it), but
  nothing loads it automatically, so the injection path is closed rather than narrowed.
- The env channel already exists and carries no meaning to pptmstr's containment reading. The prompt
  change rides the `policy` value `lead_briefing` already branches on, so prompt and gate are decided
  by the same value (`_system_prompt`'s docstring).
- The same predicate applies to a `STRICT` session with no reviewer, which is denied the same write.
  Whether that case gets the same treatment is part of the build, not this record.

## Recommendation

**(c).** It is the only option that makes the prompt true while leaving the unattended boundary
exactly where it is and closing the injection path rather than narrowing it. (a) is rejected for the
reason the region check exists: it opens an unreviewed channel from the least-supervised session
into every later session's system prompt. (b) is defensible but couples memory to the containment
string, puts auto-loaded files in the working tree, and still lets an unattended session's text
reach the next session there without review.

Within (c), give the session the repository's memory index to read, by path in the briefing, so
that turning auto memory off does not also take away the context it had.

**The choice is the operator's.** The memory directory is outside the boundary (`cwd`, enforced for
the write tools by `_escapes_write_region` and for `Bash` by the sandbox) that is what makes an
unattended session safe to leave running. Any option that lets an unattended session write there
moves that boundary, and moving it is not a call for the team to make.

## Open

- **O1.** Measure, on the installed CLI, that `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` through
  `ClaudeAgentOptions.env` removes the memory section from an SDK session's prompt. Read from the
  documentation only.
- **O2.** Where the lessons directory lives under `cwd`, and whether pptmstr adds it to
  `.git/info/exclude` for a worktree it creates.
- **O3.** Whether a `STRICT` session with no reviewer is treated the same as `AUTONOMOUS` here.
