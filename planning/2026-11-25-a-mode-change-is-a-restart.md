# A mode change is a restart

**Dated:** 2026-11-25 · **Status:** built. B1 and B2 in `4f7155a` (`launcher.restart_spec`, the launch with no opening), B3 in `53e2d13` (`app._restart_as`), B4 in `e1d6716`, B5 in `2d14012`, the B7 probe in `2d11f8c` and its measurement in `27f07bb`. The evidence below is as of 2026-11-25, before any of it was built. · **Found by:** board
task `op-mode-restart-design`. · **Decision it serves (relayed from the task text, not heard):** the
operator, 2026-11-25, "mode changes should always flow through a full restart." · **Evidence:**
HEAD `a28f951`, with a working tree that carries other agents' uncommitted builds, among them
`op-nomemory` (claimed, in flight) in `driver.py` and `app.py`. Line numbers are that working tree's
on 2026-11-25 and will drift; symbols are the citation. Every statement carries **(read)**, **(run)**
or **(relayed)**. **Nothing was run for this record**: no test, no session, no probe. The one
measured result it leans on is borrowed and says so. · **Revised 2026-11-29** (board task
`mode-rec`): the level decides the sandbox, below. Nothing was run for the revision either.

## Revision, 2026-11-29: the level decides the sandbox

**The operator's words (relayed from the `mode-rec` task text, which quotes them from the lead's
pane; not heard by this record's builder):**

- "I don't think sandboxing is orthogonal. The mode level dictates the sandboxing, no?"
- On the lead's 'A mode change becomes "restart at the new level", and the sandbox follows':
  "That is _exactly_ my expectation."
- On the lead's proposed exception, that a requested session above its requester's level would be
  sandboxed: "A requested session is a manual approval in all circumstances. Why make it more
  complicated by adding sandboxing to modes that are normally unsandboxed?" There is no exception.

**The rule, with no exceptions:** the level decides the sandbox. `STRICT` and `PERMISSIVE` are
unsandboxed; `AUTONOMOUS` is sandboxed (`Policy.requires_containment`, True for `AUTONOMOUS` and
only for it, **read**). That holds for New Task, resumes, restarts and requested sessions alike. A
mode change is a restart at the new level.

**What it supersedes in this record:**

- **R4b, the containment ratchet, is dropped.** A restart from `AUTONOMOUS` to `STRICT` or
  `PERMISSIVE` resumes unsandboxed, by design. After a narrow to `STRICT` every call is gated, so
  the operator reviews everything the session does. `PERMISSIVE` adds only shellscan-passing
  `Bash`, a rung documented as "deliberately not paired with containment" because it refuses
  writes and egress syntactically (`gate.policy.Policy`'s comment on the member, **read**).
- R1's containment bullet: `containment` = `containment_settings()` exactly when
  `requires_containment(rung)`, and never because the running process is contained.
- The recommendation's item (3), §4's "contained to uncontained happens only through the form",
  §4's defect paragraph, B1's "containment is never dropped" test, B7's "still sandboxed (R4b)"
  verdict, and the "Records this one touches" line that R4's return-leg cost "is avoided by R4b".
  Each is marked where it stands.

**Kept:** R4a, the brake (narrow live at once, then restart), is the lead's default, because a
restart can take about 10 s to bite (§3 Cost 2). The assumption that a revoke ends work in flight
stays an assumption. R1's `from_request` and grants bullets are unchanged.

**Not built (read):** the tree still implements the ratchet's counterpart for requested sessions.
`launchrequest.contained` ORs in the requester's containment and a rung above the requester's,
`launcher.resume_spec` contains when `recorded_contained` is not False, and `fleetsync.launched`
writes the sticky `contained_by_request`. Those are the session-request record's to change (its
S19 revision); this record boards nothing.

## The property this record holds

**No running CLI process is ever moved to a different rung or containment in place. A change of
mode ends the process and resumes the same session id under a spec rebuilt for the new mode, and
the brake is no slower than it is today.**

The second sentence is this record's, not the operator's. It is argued in §3 and marked for the
operator there.

## Why (read, except where marked)

A live move today assigns one field, `AgentSession._policy`, which the gate reads on every call
(`driver.AgentSession.set_policy`, driver.py:1788). Everything else a mode decides was fixed when
`run` built the options (`driver.AgentSession._options`, driver.py:3309), and nothing rebuilds it:

| Fixed at `_options` | Where | What a live move leaves behind |
|---|---|---|
| Environment | `_env` (driver.py:3288) | `AUTO_MEMORY_OFF` is decided by the rung at start. Moved to `AUTONOMOUS` live, the session keeps auto-memory on and its prompt goes on advertising the memory directory; `_escapes_write_region` is the only thing refusing the write (`_env`'s own docstring). Moved down from it, memory stays off. *`_env`'s auto-memory branch is `op-nomemory`'s uncommitted work.* |
| System prompt | `_system_prompt` (driver.py:3160) → `templates.lead_briefing(policy, contained, grants, from_request, subagent_cap)` | Describes the start rung. A live move sends a notice instead (`_tell_policy`, driver.py:4111). |
| Worker prompts | `_team` (driver.py:3108) → `worker_prompt(role, brief, policy, contained, grants)` | Same: every `AgentDefinition.prompt` names the start rung, and no notice reaches a worker. |
| `--settings` (containment) | `containment` property, no setter (driver.py:1712) | Cannot change. `set_policy` refuses a rung that `requires_containment` on an uncontained process (`_unpaired`, `UncontainedAutonomy`). |
| Grants and the bus's command tools | `grants`, `bus.build_server`, both gated on `contained` | Cannot change. |
| Sub-agents in flight | the CLI process | They inherit the new rung at their next gate call (`_policy_for`, `inherits_to_subagents`), but their prompts say the old one and nobody tells them. |

`ui/gate_menu.py`'s module docstring already states the prompt half of this to the operator ("The
agent's briefing still describes the rung it started under"). The operator's decision removes the
class of state rather than documenting it.

## 1. Every surface that changes a session's mode today (read)

Writers of `AgentSession._policy`: `__init__` (driver.py:1592) and `set_policy` (driver.py:1839).
`revoke_policy` (driver.py:1844) is `set_policy(Policy.STRICT)`. Nothing automatic writes it since
2026-09-21 (the field's comment). `interactive`, the other unattended predicate, is written only in
`__init__` (driver.py:1561). `bus.py`, `commandbus.py`, `channels/` and `fake_driver.py` read the
policy and never set it (grep).

| # | Surface | Path | Live or restart |
|---|---|---|---|
| S1 | Health pane, "narrow to strict" | `ui/health.py:618` → `HealthActions.revoke_policy` → `app._revoke_policy` (app.py:5187, wired at app.py:6753) → `revoke_policy` | live |
| S2 | Card menu Gate row, `Kind.NARROW_LIVE` to the lowest rung | `gate_menu._row` (gate_menu.py:158) → `session_menu._gate_entry` (session_menu.py:536) → `_move_gate` (session_menu.py:1146) → `Actions.revoke_policy` → `app._revoke_policy` (wired app.py:5690) | live, no question asked |
| S3 | Card menu Gate row, `Kind.NARROW_LIVE` to a middle rung (`AUTONOMOUS` → `PERMISSIVE`) | `_move_gate` (session_menu.py:1149) → `Actions.set_policy` → `app._set_policy` (app.py:5230, wired app.py:5697) | live, no question asked |
| S4 | Card menu Gate row, `Kind.WIDEN_LIVE` (any widening the guard admits: anything below `AUTONOMOUS`, and `AUTONOMOUS` on a contained process) | gate_menu.py:188 → `GateAsk` confirm → `_move_gate` → `app._set_policy` | live, after a question |
| S5 | Card menu Gate row, `Kind.CONTINUE_AS` on a running session (a rung that needs containment the process lacks) | gate_menu.py:173 → confirm → `Actions.resume_as` → `app._open_resume` (app.py:5493) → `resume_form.press` (resume_form.py:919) → `launcher.resume_spec` (launcher.py:1238) → `app._go` (app.py:3919) → `SessionPool.submit` (pool.py:150) | **restart, already built** |
| S6 | Card menu Gate row, `Kind.CONTINUE_AS` on an ended session ("Resume as …") | gate_menu.py:143 → same as S5 | resume of a stopped session |
| S7 | New Task's session picker with a rung ticked | `LauncherState.resumed` → `resume_spec` → `_go` | resume, and it retires a live run under the id if there is one (`submit`) |
| S8 | `request_session`, approved | `launchrequest` → `app._launch_from_request` (app.py:4779) | a new session, not a change; listed because it is the one place a rung and a containment are chosen apart (§4). *Since the 2026-11-29 revision they are not: the level decides, and the code that still chooses them apart is to change.* |

The rail is not a separate surface: it hosts the card menu (`session_menu.draw_popup`, rail.py:1473,
with `app._card_wiring`), so S2–S6 are the rail's rows. `draw_confirm` (app.py:5789) is where S4 and
S5's questions are answered.

**Where the task text and the tree disagree.** Item 4 of the task asks for uncontained-to-contained
to restart "anyway". It already does: S5 is that flow, built, and `gate_menu`'s docstring says the
menu "never offers a click whose only outcome is a raise". What the decision changes is S1–S4.

## 2. The restart flow

### What exists (read)

S5 is most of the mechanism. `submit` retires the live run (`_retire`: `teardown_requested`, then
cancel), holds the successor unannounced until the old run's task has unwound, then admits it into
the slot the old run held (`_succeeding`, `_occupied`). That closes both hazards the 2026-10-07
record's O3 raised for a same-id relaunch (the `finally` popping the successor's entry, and the
pool count). The resumed process gets a fresh `_options`: env, system prompt with `snapshot: False`
so the new briefing applies on resume, worker prompts, `--settings` from the spec. At connect,
`mode_change_notice(last_ran, …)` tells it, as its own turn ahead of the opening
(`AgentSession.run`, driver.py:3732–3750), that its policy, containment or write region differs
from its last run.

**Borrowed measurement (relayed):** `scripts/verify_resume_containment.py`, run once on 2026-10-12,
n=1 per direction, SDK driven directly and not `AgentSession`: a resume that passes containment is
sandboxed (both writes and the off-allowlist fetch denied), and a resume that passes no settings is
**released**. As recorded in
`planning/2026-10-12-session-control-and-the-inter-team-record-in-one-sequence.md`. The second half
matters for §3.

### What the restart has to be (proposed)

**R1 — One function builds the restart's spec from the live session, not from the form.** Call it
`launcher.restart_spec(session, rung)`. It takes cwd, session base, template, model, effort, cap and
brief from the running `AgentSession` (so the 2026-10-07 O1 defect, resuming into the launcher's
cwd, cannot occur on this path), and:

- `policy` = the target rung;
- `containment` = `containment_settings()` when `requires_containment(rung)`, and only then
  (the 2026-11-29 revision). *Superseded:* "or the running process is contained" (R4b);
- `from_request` = `session.request_refusal is not None` **or** `launcher.recorded_from_request(id)`.
  The live object is the stronger evidence; the file is the weaker one sreq-resume rests on and is
  "decoration, never evidence" (builder-169's note on that task). Either one makes it a requested
  session;
- `grants` = none (R6);
- no opening message (R2).

It goes through `_go`, so every launch-time check runs: the CLI version for a contained spec,
`refusal_for` against pptmstr's own checkout, the worktree and grant checks.

**R2 — The restart sends no opening of the operator's.** `run` sends `self.task` when `message` is
None (driver.py:3738), which on a restart would re-send the session's original task as though the
operator had typed it again. The restart needs a third value, "no opening": the connect sends the
mode notice only, and `_say_started` fires on the notice's hand-over. The notice (templates side)
says the operator changed the gate, what the new gate is, that any turn in progress, approvals
waiting and workers ended with the old process, and, for a narrowing, to wait for the operator's
next message before resuming work. **Unmeasured:** whether a model handed only the notice resumes
work regardless. The live `_tell_policy` path already has that property and nobody has watched it.

### What happens to each kind of state (read unless marked)

| State | What the restart does | Proposed |
|---|---|---|
| A turn in progress | Cancelled. `_retire` cancels the run task. What the CLI's JSONL holds for a turn cut mid-call, and whether a resumed CLI re-issues the call, is **unmeasured** (sreq-0 says the same of parked calls). | Restart at once, not at a turn boundary (R3). The confirm names it when the root is mid-turn (`session_menu.mid_turn`). |
| Parked approvals and requests | Lost, as sreq-0 found (`planning/2026-11-24-a-lead-proposes-a-session.md`, "A parked request does not survive…", read there and relayed): the cancelled `_park` emits `ApprovalResolved(approved=False, from_operator=False)` and the hook returns nothing. Nothing on disk reads as approved. A parked `request_session` leaves no `request.json`. | Accept. The confirm says how many will be dropped. The model is told by R2's notice, which the cancel path does not do today. |
| Sub-agents | Die with the process. Their rows end through the run's teardown. | Accept; they cannot survive a process boundary. |
| Board tasks they claimed | Stay held. The board is in the store and the board log, keyed by session id, and a resumed id keeps it (`_start_launch` reads the log only for an id this process has not run). The holders become "an agent of an earlier run", which `lead_briefing` already tells the lead it may `release_task` (templates.py:817). | **Do not auto-release.** The notice says the workers ended and their claims read "from an earlier run". The lead decides, as it already does after any resume. |
| Links | Membership is by session id and survives. Mail that arrives during the teardown gap waits: a peer wake for a session not running is decided at its next `SessionSettled`, which `_start_launch` emits behind the announce of a held successor (`intents.SessionSettled`, app.py:4195–4219). | Nothing to reconnect. **Not watched end to end** across a mode restart. |
| Connectors (MCP) | Rebuilt by `_mcp_servers` in the new `_options`. | Nothing to do. |
| `from_request` | `resume_spec` reads it from the session file at each press (sreq-resume). | R1 reads the live session first and the file second. Must not break depth 1. |
| Brief | Keyed by session id (`<config>/briefs/<id>/`); found again. | Nothing to do. |
| The card's transcript | `AgentSpawned` rebuilds the root's `AgentRecord` with the new session's `Transcript` (store/__init__.py:589). Whether that object carries the earlier run's text was **not read**. | Check in B3's test; the 2026-10-07 O6 "this session changed mode" display is still open and not proposed here. |
| The session file's gate | Written by `fleetsync.launched` for the new run; `_note_gate`'s live write goes away with the live move. | — |

**R3 — At once, not at a turn boundary.** The 2026-10-07 record's R3 proposed waiting for a turn
boundary. S5 as built ends the run at once and says so in its question. A boundary wait has no
bound: a turn blocked on a parked approval, or a lead in `_await_subagents`, may not reach one for
hours, and the restart becomes a pending state that needs its own display and its own cancel. A
widen that can wait is one the operator can make later. Open: a "restart when idle" variant for
widenings only, if the operator wants it.

## 3. Narrowing, and the brake (proposed; operator should see this)

"Always" includes `revoke_policy`. Two costs, one of them not in the task text.

**Cost 1, the one the task names: a narrow now kills in-flight work.** Today S1 changes the next
gate decision and nothing else: "a call already let through is not stopped" (gate_menu.py:153). A
restart ends the turn, every parked approval and every worker. For a revoke that is arguably the
point: the operator pulling the brake wants the work to stop, and today the brake does not stop a
running `Bash` or a sub-agent mid-task.

**Cost 2, the one the task does not name: a restart is slower to bite.** `_start_launch` awaits
`cli_version.check_installed_cli` for any contained spec, up to ten seconds, before `submit`
cancels anything. Through that wait the old process keeps running under its old rung, and the gate
goes on releasing calls. Today's brake bites at the next gate call.

**R4a — A narrowing applies the narrow rung live first, then restarts.** `set_policy` to a lower
rung cannot raise, so the press does both: the gate is narrowed before the press returns, and the
restart follows to rebuild everything else. The live write lasts only for the teardown. If `_go`
refuses the restart (CLI check, shutdown), the session keeps running narrowed live, is told by
`_tell_policy`, and the operator is told the restart did not happen. That is today's behaviour as a
fallback, never as the mode of record. This keeps the decision's letter (the mode the session runs
under afterwards is a restarted one) and does not trade away the brake's latency.

**R4b — dropped by the 2026-11-29 revision; kept below as the argument the operator declined.**
The live narrow of R4a keeps the sandbox only for the teardown; the restarted process is
contained exactly when its new rung requires it. *Withdrawn text:* "A restart never removes
containment." `resume_spec` pairs rung and containment both or
neither, so a narrow from `AUTONOMOUS` built through it would resume **uncontained**, and the
borrowed probe measured that a resume with no settings is released. That is the 2026-10-07 R4 cost:
a conversation that ran unreviewed handed to a process with the whole machine. Today's live narrow
keeps the sandbox, and the health pane is the operator's main brake. So `restart_spec` keeps
containment whenever the running process had it, at any target rung. Dropping the sandbox stays
possible, but only through the resume form, where the operator chooses it on screen. A contained
`STRICT` session is "a sandbox around a gate that is still asking" (launcher.py:3010), which no
New Task launch produces. It already exists today after every live narrow, and requested sessions
start in it (`launchrequest.contained`), so this adds no new arrangement.

**R4c — Narrowing to the lowest rung asks nothing.** It is the brake, and a confirm in front of it
is latency. Narrowing to a middle rung asks, because it is not a brake and it now ends work.

**Recommendation:** R4a + R4c (the 2026-11-29 revision; R4b is dropped). **Operator, please look
at:** (1) whether killing in-flight work on a revoke is wanted, which this record still assumes;
(2) R4a's live-then-restart, which is the one place the decision's "always" is read as "always ends
in" rather than "only through", and which the lead keeps as the default. *Answered:* (3) R4b's
ratchet; the operator's rule is that the level decides the sandbox.

**The cost the revision accepts (read).** The borrowed probe's second half (§2, relayed) now
describes the design rather than a hazard: a narrow from `AUTONOMOUS` resumes a conversation that
ran unreviewed in a process with no sandbox. Under `STRICT` every call it makes parks for the
operator. Under `PERMISSIVE` shellscan-passing `Bash` runs unasked and unsandboxed, as it does for
any `PERMISSIVE` session, and the restart's notice (R2) is the only thing that tells the model its
reach changed.

*Decided (relayed by the coordinator lead, 2026-11-29, c-62400227930c):* the operator accepts
this leg. Their words: "This should be obvious. Yes. That's fine, why wouldn't it be given the
function as it stands now?" A narrow from `AUTONOMOUS` may go to any lower level, `PERMISSIVE`
included, and the restarted session takes that level's containment. There is no STRICT-only rule.

## 4. Containment changes (read)

Uncontained to contained (any move to `AUTONOMOUS` from an uncontained process) must restart,
because `--settings` is on argv, and already does (S5). Under this design every move restarts, so
the special case disappears from `gate_menu`: there is one kind of act on a live session, a
restart. The rows still have to say which moves add the sandbox, because that changes what the
agent can do.

Contained to uncontained happens through any restart to `STRICT` or `PERMISSIVE` (the 2026-11-29
revision). *Superseded:* "only through the form (R4b)".

**A defect found on the way (read, not run). Withdrawn by the 2026-11-29 revision:** under the
level rule a requested `STRICT` or `PERMISSIVE` session is never contained, so `resume_spec`
deriving containment from the rung alone is correct, and `op-resume-contained`'s carry (later
`op-sticky-fix`'s `contained_by_request`) is what is now to be undone. The finding as written: `launchrequest.contained`
makes a requested session contained whenever its requester is, or its rung is above the
requester's (S19: "never less than the requester has"), so a requested `STRICT` or `PERMISSIVE`
session can be contained. `resume_spec` derives containment from the rung alone and has no
containment input. So resuming such a session through the resume form or the picker brings it back
**uncontained**, which breaks S19 on every resume. R4b's rule, applied in `resume_spec` to a
recorded-contained session, would fix it there too. Sent to lead as a concern.

## 5. Build plan (as proposed on 2026-11-25; every step has since landed, see Status)

Ordered. Each step names its files, its tests and the property it must not break. When this plan
was written none of the new test files it names existed; they all do now.

**B1 — `launcher.restart_spec`.** Files: `pptmstr/ui/launcher.py`, `tests/test_restart_spec.py`.
A pure function from a session's facts and a target rung to a `LaunchSpec` (R1). `containment` =
`requires_containment(level)` (the 2026-11-29 revision). Tests: every
(start rung × contained × target rung) cell; the spec is contained exactly when the target rung
requires it, so a contained `AUTONOMOUS` session restarted to `STRICT` or `PERMISSIVE` is not
(*superseded:* "containment is never dropped"); `from_request` true when
either the live refusal or the file mark says so; cwd is the session's and never the launcher's;
grants are empty. Must not break: *"`resume_spec`'s output is unchanged for every existing caller."*

**B2 — A launch with no opening.** Files: `pptmstr/model.py` (`LaunchSpec`), `pptmstr/driver.py`
(`AgentSession.__init__`, `run`), `pptmstr/templates.py` (the restart wording of
`mode_change_notice`'s text, or a sibling), `tests/test_restart_opening.py`. The connect sends the
notice only, `_say_started` fires on its hand-over, and the notice says what ended and, for a
narrowing, to wait. Must not break: *"A launch or resume with an opening sends exactly what it
sends today, notice before opening included."*

**B3 — `app._restart_as(state, node, rung)`.** Files: `pptmstr/app.py`,
`tests/test_restart_as.py`. Narrowing: live `set_policy` first (R4a), then `_go(restart_spec(...))`.
Widening: `refusal_for` as `_set_policy` does, then `_go`. A refused restart is reported with
`_not_done`, and after a narrowing the live narrow stands. `_set_policy` and `_revoke_policy` become
callers of it. Tests: the gate is narrowed before the function returns, whatever `_go` does; a
refused widen leaves the rung where it was; the successor is held behind the old run
(`SessionPool` with a fake client); the store's root record after the swap. Must not break: *"A
narrowing is in force at the gate before the press returns."*

**B4 — The surfaces.** Files: `pptmstr/ui/gate_menu.py`, `pptmstr/ui/session_menu.py`,
`pptmstr/ui/health.py`, `tests/test_gate_menu.py`, `tests/test_session_menu.py`,
`tests/test_health.py`. `Kind.NARROW_LIVE` and `Kind.WIDEN_LIVE` give way to restart rows. Their
`sentence` says what ends: the turn, the number of parked approvals, the workers. S1 and S2 stay one
click with no question (R4c), and the rest ask. `CONTINUE_AS` remains for an ended session and for
"change containment" through the form. Must not break: *"Narrow to strict is one click from both
health and the card menu."*

**B5 — No live widening below the UI.** Files: `pptmstr/driver.py`, `tests/test_driver.py`,
`tests/test_gate.py`, `tests/test_app.py`, `tests/test_contained_flag.py`. `set_policy` refuses any
move up the ladder on a running process (raise, as `UncontainedAutonomy` does), so nothing but a
restart can widen. **Test churn is large:** 19 lines in `tests/test_driver.py` alone call
`set_policy` with `PERMISSIVE` or `AUTONOMOUS` (grep count, not each read; most set up a scenario), and need a session constructed at the rung instead. Must
not break: *"No code path raises a running process's rung."*

**B6 — Records.** Files: this record, `planning/2026-10-07-a-session-can-continue-under-a-different-mode.md`
(a pointer under R3/R4), and `gate_menu.py`'s module docstring (written with B4). Must not break:
*"Every statement is marked read, run or relayed."*

**B7 — Probe, operator-run (needs a real CLI and the network).** Files:
`scripts/verify_mode_restart.py`. Through `AgentSession` and the pool, not the SDK directly: start
contained `AUTONOMOUS`, park a call and spawn a worker, narrow (B3), then read from disk and the
JSONL what the cancelled turn and the parked call became, whether the resumed process is
sandboxed exactly when its new rung requires it (*superseded:* "still sandboxed (R4b)"), and whether a notice-only connect (B2) leaves the model idle. Must not break:
*"Verdicts are read from the filesystem and the transcript, never from the model's account."*

B1 and B2 are independent. B3 needs both. B4 and B5 need B3. B7 needs B3 and can run beside B4.

## B7 measured (run)

The operator ran `scripts/verify_mode_restart.py --arm both` on 2026-11-30
(cmd-20261130T050701Z-23f4983da4ba, exit 0, about 4 min, CLI 2.1.300). The output was left in the
untracked `scripts/verify_mode_restart.last.txt` and not committed; what it showed is quoted below. Nothing can park under `AUTONOMOUS`, so the probe has
two arms, as builder-222 corrected:
- **contained** (AUTONOMOUS, sandboxed) with a `sleep` call in flight and a worker, narrowed to STRICT;
- **parked** (PERMISSIVE) with a `Write` parked at the gate and a worker, narrowed to STRICT.

The verdicts are read from files on disk and the CLI's JSONL, not from the model:

| Question | Contained | Parked |
|---|---|---|
| The cut call | did not complete; the JSONL holds a tool_result with `Exit code 137` | did not run; the tool_result is the CLI's refusal text |
| Re-issued on resume (O3) | no | no |
| Worker | ended with the run | ended with the run |
| Model after a notice-only connect (O2) | idle: a reply and no tool_use in 45 s | idle |
| Sandbox after the restart | **unsandboxed**, as the level rule requires; the host control landed, and the write was refused before the restart and landed after it | n/a |
| Old run's parked approval | n/a | cleared from the operator's queue (read from pptmstr's store, not the CLI) |

So O2 and O3 are answered for this CLI: a model handed only the notice waits, and a call cut by
the restart is not re-issued on resume. The probe also logged "a notice of pptmstr's was held
and never sent". That is the live narrow's notice to the old process, which ends at once, so it
is harmless.

## Open

- **O1.** "Restart when idle" for widenings (R3). Not proposed.
- **O2.** Whether a notice-only connect leaves the model waiting (R2, B7).
- **O3.** What the CLI keeps of a turn cancelled mid-call, and whether it re-issues a cancelled
  parked call on resume. Unmeasured since 2026-10-07 and in sreq-0.
- **O4.** The "this session changed mode" history display (2026-10-07 O6). Untouched here.
- **O5.** Grants on a restart. R1 arms none: a restart to a contained rung loses `run_granted` until
  the operator resumes through the form, which re-reviews them (the 2026-11-20 grants record's O1,
  "They need a re-review"). Carrying them silently would be a grant nobody re-reviewed.

## Records this one touches

None is edited by this record.

- `2026-10-07-a-session-can-continue-under-a-different-mode.md`. Its D1–D4 are the operator's earlier
  words. D1 (setup, then resume autonomous, to keep context) is what S5 built and what this
  generalises. D3 floated "a way to switch the mode", and this answers it as a restart. D4 assented
  only to the ordering of mechanisms and is not engaged further. R3's turn boundary is declined
  (§2 R3). R4's return-leg cost is accepted by the operator's 2026-11-29 rule (*superseded:*
"avoided by R4b, not accepted"). Its "Live widening is unguarded
  below the UI" is out of date: `_set_policy` now guards the directory, and S4 is a live caller.
  B5 closes it in the other direction.
- `2026-09-03-a-dangerously-autonomous-mode.md`, §4: containment is per launch. Unchanged.
- `2026-11-25-an-unattended-session-has-memory-it-can-write.md` and `op-nomemory`. A restart is what
  makes `AUTO_MEMORY_OFF` true for a session that becomes unattended.
- `2026-11-24-a-lead-proposes-a-session.md`. sreq-0's park finding is relied on. S19 was the
  defect in §4; since the 2026-11-29 revision S19's containment is `requires_containment(level)`,
  revised there in the same task (`mode-rec`).
