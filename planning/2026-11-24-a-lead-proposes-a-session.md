# A lead proposes a session, and the operator approves it on its own row

**Dated:** 2026-11-24 · **Status:** slice 1 (S3–S10, S7 without the count) is built as
`sreq-1`; S7's count and S8's `denied.json` as `sreq-2`; S11 and S12 as `sreq-3`; links (S13)
as `sreq-4b`; the briefing (S14, S18) as `sreq-5c` and `sreq-solobrief`; the steward match
(S14) as `sreq-6c` and `sreq-public`; the slash rule (S6) as `sreq-slash` and `sreq-slash2`;
and the review's fixes as the tasks the Build plan lists. As-built notes under S3–S9, S11–S14 and S18 say where the code
departs from the design, and **Known gaps** lists the accepted costs and open items. Each note
was checked against the code by **reading** it at the time of writing (builder-171, sreq-record3c;
S6's slash note builder-173, sreq-record4);
a note marked **run** rests on a measurement its task reports, and the task is named. A live CLI
has run only the gate's stamps into the handler and the project-settings probe, not a launch
(Probe commands). The operator's rulings
of 2026-11-24 are **decided** and quoted as relayed by the coordinator (#coordinator-feature,
`c-982a40947697`, `c-51420371e440`, `c-c4b97df5bc63`, and for S17 and S18 `c-e8a51fdd22f8`,
`c-e32dadd3106e`); the message ids were not opened by this builder. Every other S below is
**proposed**: the team's, written in an unattended round, and not the operator's until read. ·
**Revised 2026-11-29** (board task `mode-rec`, nothing run): S19's containment is now
`requires_containment(level)`, for requests and resumes alike; S19 lists what that supersedes,
and the tree does not yet build it. · **Revised 2026-12-04**, by
[`2026-12-03-spinning-off-a-session-is-one-approval.md`](2026-12-03-spinning-off-a-session-is-one-approval.md)
(built on `feat/easy-spinoff`): a request may name `base` and, in place of `branch`, a
`directory`; a worktree named as `repo` is no longer refused outright; each hold is a value
with a kind, a one-line reason and a remedy; pptmstr's own repository can be started as a
separate clone. K3, K4, K5, S6 and S7 below carry those changes as dated notes, and Known gaps
lists what is open. That record says what each was **run** against and what was not: no
live approve, CLI launch or sandbox probe has run any of it. · **Board task:** `des-spawn` (specification v3). · **Builds on:**
[`2026-11-20-an-agent-makes-a-worktree-where-pptmstr-keeps-them.md`](2026-11-20-an-agent-makes-a-worktree-where-pptmstr-keeps-them.md)
("des-wt"). Its proposals stay deferred and are cited here; its D1 and O2 carry the operator's
2026-11-25 worktree decision (S20's pointer). ·
**Evidence (the design):** HEAD `a28f951`, working tree of `feat-coordinator-and-bug-fixes` with other
builders' edits to other planning records in flight. Every code claim is **read** and cited by
symbol. Nothing was run: no test, no session, no git command beyond reading `HEAD`.

**Why a new record and not a revision section in des-wt.** The task allowed either. Three reasons
for this one: des-wt is not formally re-opened, and the operator wants to read its details first,
so a revision inside it would read as a re-opening; this design must stand on its own (the task
says so), which a revision section cannot; and the board task's `touches` names only this file.
The task text proposed the name `a-lead-requests-a-session.md`; `touches` names this one, and
`touches` is what a builder may write, so this name is kept.

## The operator's words (relayed)

> One more feature I want from the coordinator-feature team are new functions that can start new
> sessions itself.

> Wouldn't we want this to look like any other tool invocation?

On the steward route: "Recommended". On links: "The author usually", and "a new session can link
arbitrary sessions and not necessarily the session requesting the launch". On autonomous sessions:
"an autonomous session should largely refuse", with an autonomous-launch research mode ("a step
beyond the initial 'dangerously autonomous' idea") as future work. And the requirement that
shapes the rest:

> write this in such a way that we can easily modify the approach. It might take a few iterations
> to nail down.

## Three layers, and what each may change

| Layer | Holds | May change without touching the others |
|---|---|---|
| **(a) Record and tool** | the tool's arguments, the request id, the record on disk, the outcome union | grows only: new optional fields, new outcome variants, new files beside the old |
| **(b) Presentation** | how a request reaches the operator: today the ordinary parked-call row, its keys, its edit, its batch exclusion, what resolution the row shows | sync or async, what the row draws, which keys, which batch forms skip it |
| **(c) Policy** | who may ask (rung, attended, root or not), the ceilings, the steward route, and later the research mode | every refusal and every admission |

The test that they are separable: (b) and (c) read (a)'s record and never write a field into it
that only they understand. An approval is recorded as *who approved and how* (S8's `approval`),
a union that can grow a variant for the research mode without the operator's variant changing.

## Decisions

### Decided by the operator (relayed)

- **S1 — des-wt R1, R2, R4, R6, R8 and R9 hold; R7 is superseded by S20** *(decided)*. In one
  line each, so this record stands alone:
  - R1: no agent-callable tool runs git. The operator's approval is the only thing that runs
    `launcher.make_worktree`, which runs git unsandboxed as the operator, hooks and filters
    included (`worktree` module docstring, "Constraints on whoever does call it", **read**).
  - R2: the request is for a *session in a new worktree*, never for a directory, and the agent
    names no path. The path is `worktree.place`'s, under D4's `~/.pptmstr/worktrees/<repo>/<slug>`.
  - R4: the outcome goes back to the requester (launched, refused, discarded, withdrawn).
  - R6: the sandbox needs nothing new. R8: clean-up is the operator's, unchanged. R9: pptmstr
    writes nothing in the new worktree.
  - *R7 is superseded by S20*: the briefing does not close the inside-the-repository placement.
    It tells a lead that a worktree of its own inside its directory is its own git's to make,
    kept out of git and out of the build's and linters' scan paths, and that `request_session`
    is the route to a separate session in a worktree pptmstr places. R7's sentences were never
    in `templates.py` (**run**, S20).
- **S2 — a request is a row in the approval queue, with the approve, deny and edit keys of any
  parked call** *(decided)*. *Supersedes des-wt R3* (the request as a New Task draft).
- **S17 — the steward is framing, not a mechanism** *(decided, `c-e8a51fdd22f8`, relayed)*. No
  code path names or checks the steward. The tool is the same for every caller, and its special
  handling attaches to the tool: the single approval (S4), the batch hold (S4), the autonomous
  refusal (S5), and S11's resolved row when it comes. Whether a call can wait attaches to whether
  the caller's session is attended, never to a role: that is `_no_reviewer_reason`, which asks the
  caller's rung and `interactive` and nothing about who the caller is (**read**). S14 is worded to
  agree.
- **S18 — the brief is the new session's first prompt, and the new lead checks in on its link**
  *(decided, `c-e32dadd3106e`, relayed)*.
  - The brief (`task`, S6) is the new session's initial prompt, exactly as New Task text is. The
    new lead builds its own board from it; pptmstr seeds no board. (Read here as "no tasks": New
    Task text is also written as a team's first premise by `app._seed_brief`, and S6 keeps that
    because the ruling says "exactly like New Task text". If the operator meant no premise entry
    either, S6's sentence on `_seed_brief` goes.)
  - A session launched from a request checks in on its link as its first act after reading the
    brief: it acknowledges the brief, says what it boarded, and asks its questions. This is
    briefing, not mechanism: no code waits for the check-in or checks that it came.
  - By default the check-in is a status line and the lead carries on (the coordinator's
    suggestion, adopted). A brief can ask for confirm-first instead.
  - It goes to whoever the link connects, the author by default (S13's default link).
  - *As built (sreq-5c, sreq-solobrief):* `templates.lead_briefing(..., from_request=...)`;
    the driver passes `from_request` as `request_refusal is not None` (S5's note).
    - A team lead not started from a request gets "## Asking for another session"
      (`SESSION_REQUEST_HEADING`): the arguments, `links` included; when to ask; that nothing
      but the operator's single approve starts a session and nothing makes a request
      pre-approved; the ceilings (S7); that a commit while it waits refuses the launch; to lead
      the brief with the work; the steward route as recommended only, naming the link to the
      author's lead in `links`; and, under `AUTONOMOUS`, not to call the tool. It is told to
      expect the check-in and to follow up if none comes, and not to make one.
    - A session started from a request, **whatever its template**, solo included, gets "## This
      session was started from a request" (`REQUESTED_SESSION_HEADING`): it cannot request a
      session and asks up its link instead, and it checks in on **each** live link
      `read_links()` shows once it has read the brief and boarded the work, a status line by
      default, confirm-first only when the brief asks, and says so in its result when it has no
      live link. It gets no asking section.
    - **An ordinary solo session gets no briefing append** (lead's decision, narrowing
      solobrief's specification v3): `lead_briefing(SOLO)` is empty, which keeps the recorded
      rule that a solo launch is what the SDK saw before templates existed. Its advice on asking
      comes from `request_session`'s own description in `bus`.
    - *Revised 2026-11-30 (decided, operator, `dq-56a9f1f7f574`, relayed by the lead on board
      task `skill-solo`):* "Let's just be consistent. Meaning they all get the same brief." An
      ordinary solo session now gets the going-ahead paragraph (`templates._going_ahead_lines`)
      that every team lead and requested solo lead gets, in every mode, and nothing else:
      `lead_briefing(SOLO)` is that paragraph alone, and the rest of this rule stands (no team,
      board, job, practice or asking section). A solo launch is therefore no longer what the SDK
      saw before templates existed: its system prompt always has an append. The operator's
      further "I wonder if this is more about autonomy rather than team structure" was a
      question, not an instruction, and changed nothing here.
    - *Revised again 2026-11-30 (lead's reading of the same ruling, reversible; board task
      `brief-by-mode`):* the operator's question was answered "yes, autonomy". `skill-solo`'s
      builder measured (**run**) that `lead_briefing(SOLO, AUTONOMOUS, contained=True)` was the
      going-ahead paragraph alone: an unattended solo session was never told that nobody
      answers, that `if_unanswered` is then what happens, or that an operator-only decision
      stays blocked, because the block saying so was given only to team leads and workers.
      Every unattended session, solo included, now gets the same unattended rules
      (`templates._unattended_rule_lines`) after the going-ahead paragraph. They name no team,
      board or worker; what a team adds stays in `templates._unattended_lines`. An attended
      solo session's append is still the paragraph alone, byte for byte.
      - "Unattended" is `templates.runs_unattended(policy, interactive)`: `AUTONOMOUS`, or no
        operator attached. It is the one definition: `driver.AgentSession._unattended` (the
        gate) and `_environment` (auto memory) call it too. `interactive` is fixed when the
        session is built, so it is known when the briefing is (**read**), and a change of mode is
        a restart, which rebuilds the briefing. No production launch is headless today
        (`app.py` never passes `interactive`), so the headless case is reached only by tests.
      - A headless STRICT or PERMISSIVE session is not told that nobody watching is the
        operator's choice, that the operator may write in the conversation, the sandbox's
        shape, or the cap as the volume control: those are `AUTONOMOUS`'s alone.
- **S19 — a request may ask for any level, and its sandbox is `requires_containment(level)`**
  *(revised 2026-11-29, decided, relayed from board task `mode-rec`, which quotes the operator
  from the lead's pane; this builder did not hear it)*.
  - The operator: "I don't think sandboxing is orthogonal. The mode level dictates the
    sandboxing, no?"; on the lead's 'A mode change becomes "restart at the new level", and the
    sandbox follows': "That is _exactly_ my expectation."; and on the lead's proposed exception,
    that a requested session above its requester's level would be sandboxed: "A requested
    session is a manual approval in all circumstances. Why make it more complicated by adding
    sandboxing to modes that are normally unsandboxed?"
  - **The rule, with no exceptions:** the level decides the sandbox. `STRICT` and `PERMISSIVE`
    are unsandboxed; `AUTONOMOUS` is sandboxed. That holds for New Task, resumes, restarts and
    requested sessions alike. A requested session is **not** sandboxed for being above its
    requester's level, and **not** for its requester being contained.
  - *Supersedes:* S19's containment clause as decided on 2026-11-25 (the bullet below beginning
    "The session is contained when its requester is"), and `cf-ceiling`'s "one above the
    requester's is contained". With them go S7's second bullet ("less containment than the
    requester"), S6's "contained when above the requester's", the "Not doing" line's "a rung
    above the requester's without containment, or less containment", and the parts of
    `cf-row-contained` that exist only for the old rule: the row's "(above the requester's …)"
    reason and `app._rung_moved`, since the requester's live rung no longer decides anything
    about the launch's sandbox. Each is marked where it stands.
  - **Resume containment follows the level** (2026-11-29, same source). *Supersedes* the sandbox
    parts of `op-resume-contained` (a resume contained because its file records a contained
    run), `op-sticky-fix`'s `contained_by_request` carry (`fleetsync.launched` writes it,
    `launcher.recorded_contained` reads it, `resume_spec` contains on it), and `op-unreadable`'s
    "resumes sandboxed" half (an unreadable file resumes contained at any rung). A resume is
    contained exactly when its rung requires it.
  - **`from_request` stays sticky** (unchanged): `fleetsync.launched` writes `from_request: true`
    and never false, and an unreadable session file still reads as from_request
    (`launcher.recorded_from_request` returns True for it, `op-unreadable`, **read**), so the
    resumed session cannot request. `op-unreadable`'s "cannot request" half stands.
  - **Still in force:** a requester running `AUTONOMOUS` cannot request (S5, `sreq-fix1b` (a));
    a request at `AUTONOMOUS` on pptmstr's own repository is refused (`cf-repo-fixes`); depth 1
    (S5); grants are never carried (S7).
  - **Not built (read, 2026-11-29):** the tree still implements the superseded rule.
    `launchrequest.contained` returns `requester.contained or requires_containment(asked.policy)
    or rung(asked.policy) > rung(requester.policy)`; `fleetsync.launched` writes
    `contained_by_request`; `launcher.resume_spec` contains when `contained is not False`. This
    revision records the rule and boards no build.
  - *The 2026-11-25 decision, kept as history. Its containment bullet is superseded as above;
    its other bullets stand unless marked.* **S19 (2026-11-25) — a request may ask for any rung,
    and one above its requester's is contained** *(decided, `c-561dba70981d`, 2026-11-25,
    relayed; the lead's wording of the operator's direction, task `cf-ceiling`)*. *Supersedes*
    S7's first bullet ("a rung above the requester's live rung") and `sreq-fix1b`'s (b),
    "`policy: autonomous` asked by anyone" refused until a research mode admits one.
  - The operator, as the coordinator quoted it: "The new session, having a worktree and a
    sandbox, should be allow autonomy but also, through the coordination (or even command
    requests) has the ability to perform functions outside of the sandbox if needed. However the
    intention is mostly unattended building and research." And earlier: "Why restrict if the
    user can intervene?" The new session's sandbox is the boundary, and its rung is on the row
    the operator approves.
  - The rung asked for may be any `Policy` member, `AUTONOMOUS` included, whatever the
    requester's rung; an operator's edit may set any rung too. `ceiling_refusal` no longer
    refuses on the asked rung.
  - *Superseded 2026-11-29: the sandbox is `requires_containment(level)` alone.* The session is
    contained when its requester is, when its rung requires it
    (`requires_containment`, which is already True for `AUTONOMOUS` and only for it, **read**),
    **or when its rung is above its requester's live rung** (`launchrequest.contained`, which
    `spec_for` reads). So a `STRICT` uncontained requester's `PERMISSIVE` session is contained,
    where no New Task `PERMISSIVE` session is: what it reaches beyond its requester, the sandbox
    bounds. An equal or lower rung keeps the requester's containment.
  - Unchanged: a requester running `AUTONOMOUS` is refused, at the gate (S5,
    `driver._no_launch_reason`) and at release (`sreq-fix1b` (a)); depth 1 (S5's
    `sreq-untrusted` note); no grants (S7); the sub-agent cap is the smaller of the
    requester's and the setting (`sreq-fix1b`); the count (S7).
  - The launcher's own refusals apply to a requested contained launch as to New Task's
    (**run**, `tests/test_launch_requests_ceiling.py`): `app._start_launch` reads the CLI
    version floor and asks `launcher.refusal_for` of the worktree path whenever
    `spec.containment` is set, and `AgentSession.run` asks `_uncontained_autonomy` and
    `_own_checkout_refusal` before it spawns, from the session's policy and not its origin
    (the last two **read**).
  - **The sandbox is the boundary only while the project-settings hold stands** (S11, Known
    gaps). The project-settings probe ran a committed `SessionStart` hook outside any bwrap
    under pptmstr's own options, contained or not; `launchrequest.project_hold` is what keeps a
    requested session from loading one. Narrowing that hold reopens the escape for every rung,
    and for a requested `AUTONOMOUS` session it would be an unattended one.
  - `bus.REQUEST_SESSION`'s description and its `policy` property state this rule, and that a
    session running `AUTONOMOUS` cannot request (the lead approved the edit outside cf-ceiling's
    touches). `templates`' asking section is `cf-seed2`'s.
  - *Partly superseded 2026-11-29:* the row still says the rung and whether it is sandboxed,
    but the sandbox follows the rung alone, so the "(above the requester's …)" reason and the
    `_rung_moved` refusal have nothing left to decide.
    **The rung and the sandbox are on the row** (task `cf-row-contained`, **run**,
    `tests/test_launch_requests_row_contained.py`). `app._measure_request` resolves a request it
    can judge to a `RequestedWorktree`, whose `RequestRung` holds the asked rung,
    `launchrequest.contained` of the requester as it stands at park, and that requester's rung
    and containment. The row and DETAIL draw one line from it through `inbox.request_said`, for
    example "runs: permissive, sandboxed (above the requester's strict)". A kept edit that names
    another rung is judged again on the row, by the same function and against the same
    requester; this is pure, with no git. The handler reads the requester's rung live at
    release, so the operator moving it while the request waits could change the containment.
    `app._launch_from_request` therefore refuses a request whose containment the requester's
    live rung now answers differently from the row (`_rung_moved`), as a moved `HEAD` is refused.
- **S20 — a lead may make and manage a worktree inside its own sandbox** *(decided,
  `c-561dba70981d`, 2026-11-25, relayed; the operator's direction 2 as the coordinator relayed it
  to task `cf-seed2`)*. *Supersedes* des-wt R7, which S1 had carried as "the briefing closes the
  inside-the-repository placement".
  - The operator, as relayed: "A team lead _may_ also work in the default repo and manage its own
    worktree setup that is _within_ its sandbox".
  - **Placement, by who makes the worktree: des-wt D1 and O2** (operator, 2026-11-25,
    `c-3b9b57a1bcbb`, relayed; supersedes des-wt's 2026-10-07 D1, "one worktree per session").
    One sandbox per session, with many lead-made worktrees inside it. A lead-made worktree is at
    `<repo>/.worktrees/<slug>`, made by the lead's own git as the built-in `pptmstr-worktrees`
    skill says. A pptmstr-made one is at `~/.pptmstr/worktrees/<repo>/<slug>`, for a separate
    session asked for with `request_session`. The final check is one per lead-made worktree, by
    a sub-agent that wrote nothing in it (des-wt D1).
  - What the briefing says, in the asking section every team lead that may ask is given
    (`templates._session_request_lines`, **read**; task `wt-brief`): "A worktree of your own is
    yours to make, inside your directory." Parallel features run as worktrees under
    `<repo>/.worktrees/`, each on its own branch with its own pull request, made by the lead's
    own git; pptmstr runs no git for it. The lead loads `pptmstr:pptmstr-worktrees` before making
    any, which says how to keep them out of git and out of the build's and linters' scan paths. A
    separate session in a worktree pptmstr places is what `request_session` is for.
  - Unchanged: R1. No agent-callable tool runs git, and this is the lead's own git, gated as any
    of its calls is: under `STRICT` and `PERMISSIVE` a mutating git command parks
    (`shellscan._GIT_READ_SUBCOMMANDS`, per des-wt). R2 is unchanged too: a request still names
    no path.
  - R7's three sentences (des-wt's "The inside-the-repository placement stays reachable") were
    never built. `git log -S` finds neither "never made inside" nor "inside the repository" in
    `pptmstr/templates.py`'s history, and the committed `templates.py` names no worktree at all
    (**run**). `sreq-5`'s row below names des-wt R7, and `cf-seed2` found nothing of it to change
    in place. Its text is new.
  - Not measured: whether a contained session in a linked worktree can write the exclude file,
    which is at `git rev-parse --git-path info/exclude` in the shared git directory, not at
    `.git/info/exclude` (`.git` is a file there). Only `test -w` has been tried, and it reports
    the file writable (`cf-brief-fixes`, `wt-skill`; **relayed**).
- **S21 — an operator's edit is given full power** *(decided, 2026-11-25, relayed; built as
  `op-repo-edit`)*. *Supersedes* K3's "an operator's edit of `repo` is refused, not followed",
  and the `cf-k3` notes that say so.
  - The operator: "if an operator is performing a function then the default should be allowing
    it. An explicit operator edit must be given full power."
  - An edit of `repo` is re-measured and followed. The approve press (`review.resolve`, via
    `review.ask_reread`), or the row or DETAIL drawn with the editor closed on a kept draft, asks
    `app._reread`. That runs the requesting session's own `measure_request` on the draft's
    arguments, so every park hold is asked again of the edited checkout, under
    `worktree.untrusted`, on a worker. An edit that removes `repo` reads the requester's `cwd`.
    No read is asked on a keystroke.
  - While the read is pending, or when the draft's `repo` is not the one last read, the approve
    sends nothing and is withheld (`review.REREADING`: the read was started, approve again once
    the row shows what it resolves to). The dwell (S12) runs again from when the new reading is
    first drawn. So a single press never launches a checkout the row did not show.
  - A re-read can lift a park hold, because it is a full re-measure of every hold: a held
    result keeps no reading and holds the approve, and a clean one replaces the reading.
    `app._plan_requested` plans from the reading the row shows; a released checkout that is not
    the one read fails closed. No git runs between the approve and `make_worktree` (S11 holds).
  - Not covered: a parked call whose own arguments fail `launchrequest.stated` is not re-read
    on edit and stays on its park hold. An edit of the branch alone asks no re-read (S11: a hold
    is measured for the branch as parked). No live operator press has run this (`op-repo-edit`'s
    result; **relayed**).
- **S22 — the project-settings hold is the design** *(decided, 2026-11-25, relayed)*.
  *Supersedes* S11's "interim" for the project-settings hold and its "the final fix is still
  open", and the same two statements in Known gaps.
  - The operator: "Keep the stopgap if we feel that's safe enough."
  - The hold is S11's as built (`launchrequest.project_hold`): committed settings whose
    top-level keys are not all in `SAFE_SETTINGS_KEYS` (`permissions`, `model`) or
    `STRING_SETTINGS_KEYS` (`$schema`, a string) hold, so an unknown key fails closed, as does
    anything committed under `.claude` but the settings files and a plain `CLAUDE.md`.
  - `disableAllHooks` stays recorded as the next step if a project needs requests that this
    hold refuses. The probe's facts for it are in S11 and Known gaps: it stopped the committed
    hook and kept the gate and `CLAUDE.md`, and it covers no key that runs without a hook.
- **S23 — an unattended session gets no memory writes** *(decided, 2026-11-25, relayed; built
  as `op-nomemory`)*. *Supersedes* the part of
  [`2026-11-25-an-unattended-session-has-memory-it-can-write.md`](2026-11-25-an-unattended-session-has-memory-it-can-write.md)'s
  recommendation (c) that gives the session the repository's memory index to read by path.
  - The operator: "(c) unattended sessions _DO NOT_ get memory writes … memory is a crutch and
    off limits. I don't want unattended agents rewritinng thier behaviors."
  - `driver.AgentSession._env` adds `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`
    (`driver.AUTO_MEMORY_OFF`) through the SDK options' `env` when the session runs `AUTONOMOUS`
    or is not interactive, at launch and at resume; `--settings` is untouched, so containment is
    unaffected. **The variable's live effect is unmeasured**: no CLI session has been launched to
    show it removes the memory section from the prompt, and its precedence over an
    `autoMemoryEnabled` setting is not in the docs (`op-nomemory`'s result; **relayed**).
  - A team lead and every worker in an unattended session (`templates.runs_unattended`, the
    predicate the variable follows) are told memory is not theirs to write, and that a lesson goes in a note inside the launch directory, or over a link the
    session holds (`templates.UNATTENDED_MEMORY_LINES`). It names no memory path. It says "a link"
    and not "the coordinator", because no briefing names a role (S17).
  - A solo unattended session gets the variable and no lessons paragraph: its append is the
    going-ahead paragraph and the unattended rules, which name no link (S18's solo rule, as
    revised twice on 2026-11-30).
  - A session moved to `AUTONOMOUS` while it runs keeps the environment it was started with. Its
    mode-change notice tells it memory is not its to write, and the gate's write-region refusal
    of `~/.claude/projects/*/memory` is the backstop (**run**, `tests/test_unattended_memory.py`,
    as `op-nomemory` reports it).

### The shape of the first slice

- **S3 — the request is the tool call itself, parked** *(proposed; revises the coordinator's
  P3)*. `request_session` parks at the gate as an ordinary `PendingApproval`; the operator's
  approve releases it to its handler, which launches and answers with the outcome. The requester's
  turn waits on the park, as on any parked call.
  - **Why not async first, as P3 proposed.** P3 was checked as the task asked. The queue *can*
    hold a row that blocks no call: `ObligationKind.DECISION` and `COMMAND` are records whose
    askers carry on (`model.ObligationKind` docstring, **read**). But three of the operator's and
    coordinator's own requirements are true only of a parked call. `ui.review.handle_keys` returns
    before its `a`, `r` and `e` arms on any row that is not an `ApprovalNeeded`, so S2's keys would
    need a second key path. P2's "the existing `edited_args` path" is `ApprovalResolved.edited_args`
    → `updatedInput` (`driver._allow_with`), which exists only for a parked call. And "look like
    any other tool invocation" is literally a parked call. Sync reuses the row, the keys, the
    editor, `withheld` and the batch split unchanged; async needs a new obligation kind, a key path,
    an edit path and the `read_pending` section, which is a slice of its own.
  - **What sync costs.** The requester's turn is held until the operator answers, and a park nobody
    answers is aborted at `driver.APPROVAL_TIMEOUT_S` (six hours) as a refusal with
    `from_operator=False`. A lead's background workers are not held. A headless session is refused
    at once (S5), which is the answer the operator gave for autonomous ones anyway.
  - **How a change to async stays in layer (b).** The handler's record (S8) is the same file
    either way; only *when* `request.json` is written moves, from the approval to the call. That is
    K1.
  - **A parked request does not survive a pptmstr restart or a session resume, and S3 holds
    anyway** (the coordinator's check; **read**, nothing run, at HEAD `a28f951`).
    - *Where a park lives.* The future is `Bridge._pending`, a dict in memory (`Bridge.park`). The
      row is `AgentRecord.pending` in the store's snapshot, put there by `ApprovalRequested`, which
      only `driver.AgentSession._park` emits. Neither is written to disk: the board log records an
      approval only after it resolves, and then only as `boardlog.Seen` for a single approve; and
      `store.restore._restored` places tasks, concerns and decisions and nothing else.
    - *A restart.* The app quits through `pool.shutdown`, which marks every session
      `teardown_requested` and cancels its run, then `Bridge.stop`. The cancelled `_park` emits
      `ApprovalResolved(approved=False, from_operator=False)` and re-raises, so the row leaves the
      queue and the hook returns nothing to the CLI. `Bridge.stop`'s `fail_all_pending` is the
      backstop for a park the shutdown did not reach, and that one is answered with
      `host_stopped_reason`, as `DENIED_BY_HOST`. The next pptmstr starts with no row and no
      future. Nothing can approve the old call.
    - *A resume.* A resume is a new CLI process under the same session id (`AgentSession.resume`).
      If the old run is still held, `pool.submit` retires it first (`Pool._retire`, which sets
      `teardown_requested` and cancels), so its park is cancelled as above; if it had ended, its
      park ended with it. Nothing
      re-emits `ApprovalRequested` for the old call. Whether the CLI's transcript holds that
      call as refused, interrupted or still open, and whether a resumed CLI re-issues it, was not
      read and is **unmeasured**: the CLI is not in this tree.
    - *What is lost.* The arguments as the agent wrote them, and any edit the operator had begun.
      No `request.json` or `outcome.json` exists for an unanswered park, because S8 writes them at
      the approve, so nothing on disk is orphaned and nothing reads as approved. Under sync
      there is no unanswered request to restore.
    - *As built (sreq-2):* nothing is read at start. The count reads the requester's
      `launch-requests/` directory afresh at every release (`launchrequestfile.recorded`), so
      after a restart the files are the whole account and nothing in memory can disagree with
      them.
    - *Whether the requester can file again.* Yes: the request is an ordinary tool call, and a
      new call parks a new row. Nothing pptmstr says stops it after a quit, since the cancel path
      tells the model nothing. The one text that would is `host_stopped_reason` ("Do not rewrite
      it and try again"), which reaches the model only on the `fail_all_pending` backstop; a
      resumed requester holding that text has been told not to retry when an operator is in fact
      there again. That is true of every parked call, not this tool's, and is not changed here.
    - *Why S3 still holds.* The loss is the loss of any parked call (`Write`, `Bash`, a bus write),
      which is what the operator asked this tool to look like, and it fails safe: nothing launches
      and nothing is recorded as approved. Async (K1) would keep the request across a restart only
      by writing it at the call and restoring it as a row, which is the async slice already
      priced above. What a restart argues for is K7's question, not a change of slice 1.
    - *The window that is not a park.* Between the approve and `outcome.json` the launch runs
      (`app._launch`, S9). A quit inside that window can leave a session started with
      `request.json` and no `outcome.json`. Slice 1 records nothing more; a reader of the record
      must take "`request.json` without `outcome.json`" as "launch may have happened", not as
      "pending".
- **S4 — only a single approve on the request's own row, with its body whole on screen, launches
  anything** *(proposed; confirms P4 with the mechanism that exists)*.
  - `ui.review.batch_split` already holds every connector call out of both batch forms
    (`approve_all_for_node`, `approve_everything`) and says how many it left (hands R5, built as
    H1, **read**). The request tool is added to what it holds, by name, with its own word in
    `held_back`.
  - `ui.review.resolve` sets `Decision.seen_at` only for an approve sent with `unread=False`, which
    is the single approve after `withheld` passed (built as hands H3, **read**). The gate stamps
    it into the released input beside `FROM_KEY` and `EDITED_KEY`
    (`driver.AgentSession._stamp_bus_call`), overwritten on every call for `EDITED_KEY`'s reason, so
    a model that writes the key itself gains nothing. **The handler refuses a call without that
    stamp**, so the must-not-break holds even if a later change to (b) or (c) lets the call through
    some other way: it then launches nothing and says why.
  - *As built:* the gate stamps `_seen_at`, `_request_id` and `_asked` (the agent's own
    arguments) into every released `request_session` call, over anything the model wrote. A
    release that is not the single approve carries `_seen_at` False, a value the handler refuses
    (it rejects a bool), and not None, which a CLI that drops null-valued keys from
    `updatedInput` would let the model's own value survive (`driver._stamp_bus_call`). `ui.review.batch_split` holds every request whatever is marked read-only, and
    `held_back(count, requests)` names held requests apart from connector calls; `ui/inbox.py`
    passes `review.requests_in(held)`.
- **S5 — the gate parks it on every rung and never releases it** *(proposed; the first form of
  the operator's "largely refuse")*. The tool is in no allowlist: not `BUS_AUTO`, and **not
  `REVIEW`**, because `AUTONOMOUS_AUTO` *is* `REVIEW` (`gate.tools`, **read**) and a tool there
  would launch unseen under `AUTONOMOUS`. It reaches `classify`'s final `REQUIRE_APPROVAL`, and a
  test names it there for every `Policy` member. `_no_reviewer_reason` then refuses it under
  `AUTONOMOUS` and when no operator is attached. Its sentence today ("the calls that still need
  approval are the ones this build does not recognise") is wrong for a tool this build knows, so
  the request tool gets its own: under `AUTONOMOUS` a session is started only by the operator, and
  the requester should say in its result what it would have asked for.
  - *As built:* `bus.SESSION_TOOLS = {request_session}` is a third set beside `BUS_TOOLS` and
    `PEER_TOOLS`. It is offered and stamped on every session, kept out of `BUS_TOOLS` so a
    restricted role (`templates.BUS_TOOL_NAMES`) is not offered it, and in none of `AUTO`,
    `BUS_AUTO`, `REVIEW` or `AUTONOMOUS_AUTO`. `classify` answers `REQUIRE_APPROVAL` for it by
    name ahead of every table and rung, and `driver._no_launch_reason` gives it its own refusal
    under `AUTONOMOUS` and headless.
  - *As built (sreq-untrusted, sreq-resume; lead's decision, depth 1):* a session started from a
    request cannot request another. `spec_for` sets `LaunchSpec.from_request`, and
    `app._start_launch` gives such a session `request_refusal =
    launchrequest.FROM_A_REQUESTED_SESSION` and leaves `launch_requested`, `measure_request` and
    `plan_requested` None. `driver._no_reviewer_reason` answers a `request_session` call with
    `request_refusal` ahead of every other reason, so the call is refused at the gate on every
    rung and never parks; `bus.request_session` says the same words to a call that reaches it.
    The flag survives a resume: `fleetsync.launched` writes `from_request: true` to the session
    file (never false, so a later launch cannot clear it), and both resume surfaces read it at
    the press (`launcher.recorded_from_request`) into `resume_spec`'s required `from_request`.
    A fork or relaunch (`LaunchSpec.from_record`) does not carry it and is an operator launch,
    by the lead's decision: the operator pressed it. A file without the key reads as False. A
  file that cannot be read reads as True (`op-unreadable`; `launcher.recorded_from_request`
  returns True for `sessionfile.Unreadable`, **read**), so the session cannot
  request; this stands under S19's 2026-11-29 revision.

### Layer (a): the tool and the record

- **S6 — the tool's arguments** *(proposed)*. On every session's bus, roots only (the handler
  refuses a sub-agent's call, as `read_pending` is leads-only):
  - `branch` (required): the new branch, read by the launcher's existing rules.
  - `task` (required): the new session's first message, which is its whole brief. One line is
    refused, as New Task holds on `_HOLD_THIN`. A team session gets it seeded as its first premise
    by `app._seed_brief`, unchanged. *P2 "the brief is shown whole"* is `withheld` as built: an
    approve is held until every pane showing the call had its body whole on screen, past
    `review.SETTLED_LINES` only when the operator asked for the rest.
  - `reason` (required): why, as `request_command`'s is.
  - `template`, `model`, `effort` (optional): a known template name or refused; a model from
    `model_catalog` or the default; an effort or none. These are shape and cost, not permission
    (2026-09-03 §6.7: a template is never a permission).
  - `policy` (optional, default `strict`): the rung asked for; any rung since S19, contained
    exactly when the rung requires it (S19 as revised 2026-11-29; *superseded:* "contained when
    above the requester's").
  - **Absent on purpose:** a directory or path (S1, R2), grants (S7), containment (S7), and a
    charter (S13). *Since cf-k3:* `repo` (optional) names the checkout the worktree is made
    from, a source and never where the session runs (K3). *Since 2026-12-03:* `base`
    (optional) names a branch or commit of that checkout's main repository, and `directory`
    (optional, instead of `branch`) names an existing directory the session starts in, with
    no worktree made; both are K3's. `branch` is no longer in the schema's `required`, since a
    top-level "one of" is not available to it, and `launchrequest.stated` refuses a request
    with neither (its message still begins "branch is required"), with both, or with
    `directory` and `repo` or `base`. An operator-only `checkout` (`clone` or omitted) is
    accepted by `stated` and carried to the release but is not in the schema, so a requester
    is not told of it (K3).
  - *As built:* `links` (optional) is an argument, as S13's note describes (`sreq-4b`). A task
    longer than `bus.MAX_TEXT_CHARS` is refused in the words every bus text gets
    (`launchrequest.length_refusal`, which `bus` imports). A task whose first visible character
    is `/` is refused (`launchrequest.SLASH_REFUSED`), so a requester's text never reaches the
    new session's CLI as a slash command: the task is sent verbatim as its first user prompt
    (`AgentSession.run`'s opening). "Visible" is `launchrequest._opens_with_slash`: every leading
    character that is `str.isspace()` or in Unicode category Cf or Zs is skipped first -- U+FEFF,
    U+200B and U+2060 among them -- because which characters the CLI trims before it looks for a
    command is unmeasured, so the rule refuses rather than guesses (lead's decision,
    fail-closed). A slash anywhere later is allowed. The check is in `launchrequest.stated`, so
    it runs at park (`app._measure_request` holds the row) and again at release on the arguments
    as released (`bus.request_session`), which holds an operator's edit to it too. The tool's
    `task` description (`bus.REQUEST_SESSION`) and the briefing's asking section
    (`templates`, under "Lead the brief with the work") both state the rule, so a requester
    learns it before asking. **run**: `sreq-slash` and `sreq-slash2` report tests and
    break-tests for each character class and both paths; whether the CLI itself runs a
    `/`-opening stream-json prompt as a command is **unmeasured**.
- **S7 — what a proposed session may never get** *(proposed; the must-not-break's second half)*.
  Each is a refusal, checked by the handler against the arguments as released, so an operator's
  edit is held to it too. An operator who wants more uses New Task.
  - *Superseded by S19 (cf-ceiling): a rung above the requester's is admitted and contained.
    Since S19's 2026-11-29 revision it is admitted, and contained only if its rung requires it.*
    **A rung above the requester's live rung.** Ordered as the ladder is (`Policy` docstring:
    "ordered by how much is released"): `strict` < `permissive` < `autonomous`. Read from the
    requester's `AgentSession` at release, not from its launch spec (`LaunchSpec.policy` is "the
    launch-time choice only") and not from the store's `AgentRecord.policy`, which this builder did
    not confirm follows `set_policy`. Since S5 refuses `AUTONOMOUS` requesters, the ceiling in
    practice is `permissive`.
  - *Superseded by S19 as revised 2026-11-29: the sandbox is `requires_containment(level)`, and
    a requester's containment is not carried.* **Less containment than the requester.** A
    contained requester's session is contained
    (`gate.sandbox.containment_settings`, as New Task builds it); an uncontained requester's is
    whatever its rung requires (`Policy.requires_containment`).
  - **Grants.** The `LaunchSpec` a request builds has `grants=()`, pinned by a test. Grants are
    typed by the operator in New Task and re-reviewed at every resume (`dq-1de0e4d755c2` O1,
    "They need a re-review", **relayed** from the commands record); a request is neither.
  - **A count past its allowance** (slice 2): at most 3 sessions per requester that came from its
    requests and are not at rest (*as built, below; "not final" is the 2026-11-24 wording*),
    plus its parked requests, as `command.MAX_OPEN_PER_ASKER` is 3.
    Derived from the records (S8) and the store's nodes, never stored as a counter.
  - *As built (sreq-2):* `launchrequest.MAX_OPEN = 3`. `bus._over_count` runs after every other
    refusal and before `write_request`, and the two run as one step under a per-requester
    `asyncio.Lock` (`bus._counting`), so two requests released at once cannot both take the last
    place. It reads the records on a worker first, then the snapshot (`board_world`).
    `launchrequest.open_requests` sorts each `request.json`:
    - launched, with its node present and not final: counted. *Superseded by `d8046b7`
      (2026-11-29), as are K5's "3 live" and S7's "not final" above: a launched session
      counts only while it is not at rest (`launchrequest.at_rest`), and a final or idle
      one does not.* **Idle** is `AWAITING_INPUT` with no sub-agent not final, no call
      of it parked and no peer wake pending or held for it; every other state counts,
      `RATE_LIMITED` and `FAILED` included. `FAILED` counts because it is terminal but not
      final: the driver reports an error result as `FAILED` with its client still connected,
      and a session that then answers is an ordinary session again (`model.FINAL_STATES`).
      Not taking it out of the count is a decision (cap-schema, 2026-12-04), reversible in
      `at_rest`; the operator's rule, "closed, or idle with its result delivered", does not
      speak to it. `tests/test_launch_requests_cap_idle.py` pins it, and one case there
      shows a `FAILED` root that recovers counting again.
    - launched, with no node in the store: not counted.
    - no readable `outcome.json`: counted always, as "may have launched".
    - refused or held: not counted.
    The requester's other parked `request_session` rows on `snap.approvals` are counted too.
    A records directory that cannot be listed, or a store that does not answer, refuses rather
    than counting zero. `count_refusal` names the running session ids, the unsure request ids,
    and the parked count.
  - *As built (sreq-orphan):* a request with no `outcome.json` counts until a count that would
    refuse finds that it provably launched nothing: under `worktree.untrusted`,
    `worktree.preflight` of its recorded plan (S8) answers `Cleared` -- no branch or symbolic
    ref, nothing at the path, no registered worktree -- and it is not a launch in flight in this
    process (`bus._LAUNCHING`). Then it is left out (`launchrequestfile.launched_nothing`,
    `open_requests(launched_nothing=...)`). This is derived at each such count and never
    written, so no late file can contradict a later `outcome.json`, and anything that appears
    at the planned place counts it again. A record with no plan, and a checkout git cannot read,
    keep counting. The refusal names each counted request's planned worktree. **Run** (the
    task's measurement): about 50 ms per orphan under `untrusted`, git 2.39.5; the disk is asked
    only when the plain count would refuse. *A request in place with no outcome is never freed
    this way* (`PlannedInPlace`): it makes nothing on disk for `launched_nothing` to look for,
    and nothing else identifies the session it would have started, since the directory may
    hold other sessions and the operator may have taken one off the fleet; an age-out could
    uncount a session that did start. `count_refusal` names it as "<id> (in place in <dir>)".
    It counts for ever (Known gaps).
- *As built (sreq-fix1b), S7's ceilings:* `launchrequest.ceiling_refusal` refuses a request
  whose requester is running `AUTONOMOUS` at release, whatever its rung was at park, and refuses
  `policy: autonomous` asked by anyone, until a research mode admits one (S16); both say the
  operator starts an autonomous session from New Task, agreeing with `driver._no_launch_reason`.
  Both are checked ahead of the rung ladder. *Since cf-ceiling (S19), only the first stands:
  the asked-`AUTONOMOUS` refusal and the ladder are gone, and the rung decides containment.* A requested session's sub-agent cap is the smaller
  of its requester's live cap (`Requester.subagent_cap`, read in `bus.request_session` as
  `policy` is) and the operator's setting (`spec_for(setting_cap=...)`), never the setting
  alone. Every argument is read or refused: an underscore key other than the gate's six stamps
  (`launchrequest.GATE_STAMPS`: `_from`, `_edited`, `_called_at`, `_seen_at`, `_request_id`,
  `_asked`) is refused by name.
- **S8 — the record is a directory of write-once files, beside the requester's commands**
  *(proposed)*. `sessions/<requester id>/launch-requests/<request id>/`, the layout
  `commandfile` uses and for its reason: the state is which files exist, and there is no status key
  to disagree with them. Written by pptmstr only; `gate.reach.records_written` and the sandbox's
  `denied_records` keep agents out on every rung (**read**).
  - `request.json`: the arguments as the agent wrote them, the requester's node, `at`, and
    `approval`, a tagged union: `{"by": "operator", "seen_at": …, "edited": …, "released": {…}}`
    today. A research-mode variant is a new tag; nothing reads a tag it does not know as the
    operator's.
  - `outcome.json`: `launched` (session id, path, branch, base commit), `refused` (the launcher's
    words), or `held` (`LaunchHeldOnChanges`'s words). A park that is aborted (the six-hour
    timeout, or a teardown) writes no file at all, because under sync `request.json` is written
    only at the release (S3).
  - Later files, never rewrites: `denied.json` (slice 2, written from the `ApprovalResolved` the
    store already sees, as hands H3's seen record is), `withdrawn.json` (async only).
  - *As built (sreq-2):* `denied.json` is written by `app._record_requests`, an observer half,
    on `ApprovalResolved(approved=False, from_operator=True)` for a `request_session` row. It
    takes the row's `raw_args` from the `before` snapshot, and the write runs on a worker
    (`launchrequestfile.write_denied`). It sits **alone** in its directory: a denied call is never
    released, so it has no `request.json`, and `write_denied` refuses beside one. An aborted
    park (`from_operator=False`) writes nothing, and `--fake` writes nothing. The count reads
    only directories with a `request.json`, so a denial is never counted.
  - *As built (sreq-orphan, sreq-oneplan):* `request.json` also records `planned` (`run_in`,
    `main_root`, `branch`, `path`; `launchrequest.Planned`), and it is the plan the launch
    makes, computed once. At release the handler asks the shell for it
    (`Team.plan_requested`, which is `app._plan_requested`): `launcher.plan_worktree` of the
    checkout as read at park, for the branch as released, kept in `AppState.request_plans`
    under the request id. The handler writes that plan, then launches; `app._launch_from_request`
    makes the plan it kept and no other, and refuses, making nothing, when it is missing or
    `Planned.of(kept)` differs from `request.planned`. So the orphan rule (S7) looks in the
    repository the branch was made in. A release the shell cannot plan for -- no park reading,
    a reading of another directory, a launcher hold -- is refused **before** `request.json` is
    written, so it leaves no record. `planned_of` still reads a record whose `planned` is null
    or absent, and such a record counts.
  - **Not in the board log.** A record kind an older build does not know makes its log short for
    that build, which then stops appending to it (hands R6, hands-h3, **relayed**); a directory of
    its own is invisible to older builds. The module name avoids `pptmstr/requests.py`, which is the
    numbered inter-session requests.
  - The request id is the `PendingApproval.id` of the park, stamped into the released input by the
    gate (S4), so the record and the row name one thing.
- **S9 — the outcome is the tool's reply, and the record** *(proposed)*. The handler follows
  `commandbus.request_command`'s pattern: emit an intent, await `Bridge.ask`'s future, answer.
  The shell launches through `app._launch` with a `LaunchSpec` built from the request and the
  requester's recorded `cwd`, and settles the future when `start()` has a session id or a
  `LaunchRefused`/`LaunchHeldOnChanges`; it does not wait for the session's announce, which the
  pool can hold at its cap for as long as other sessions live. A requester whose `AgentRecord.cwd`
  is None is refused at the tool (des-wt R3's rule, kept).
  - *As built (sreq-1):* the handler does not emit an intent. `AgentSession.launch_requested`, a
    typed callback the shell sets on every session it builds (`app._start_launch`, as it sets
    `on_started`), is awaited by `bus.request_session` on the session's own asyncio loop, which is
    the loop `app._go` already runs on. Every refusal the handler can decide without the shell (the
    seen stamp, the arguments, a sub-agent, no cwd, the rung) is decided before it is called, and
    a session with no callback refuses. Why: in slice 1 the store holds no fact about a request
    (S8's record is its own files, and slice 2's count is derived from those and the nodes), so an
    intent, a store arm and an effect would have added a variant to `effects.py` and to the
    exhaustive intent matches in `boardfacts.py`, `fleetsync.py` and `channels/facts.py`, plus a
    frame's hop to the draw thread and back, to carry nothing the store keeps. `LaunchStarted`
    carries the session id, and the answer is the pool's, not the announce's.
  - *As built (sreq-oneplan):* a second callback, `AgentSession.plan_requested`, set beside
    `launch_requested` by `app._start_launch`, plans the worktree before the record is written
    (S8). The handler's order: seen stamp, arguments, task length, ceilings, the wired check,
    links (S13), the plan, then the count and `write_request` under the per-requester lock,
    then the launch. `bus._LAUNCHING` marks the id between the record and the outcome.

### Layer (b): what the row shows

- **S10 — slice 1's row is the plain parked-call row** *(proposed)*. The summary names the tool,
  the branch and the requester; the body is the arguments, drawn and edited as any bus call's
  (`review.pretty_args`, `parse_edit`). Nothing is resolved before the approve, and every launcher
  refusal comes back as the outcome.
- **S11 — later, the row shows pptmstr's resolution beside the arguments** *(proposed; revises
  the coordinator's P1)*.
  - At park, on a worker, `launcher.read_checkout` of the requester's `cwd` and
    `launcher.plan_worktree` of the branch: the placed path, the base commit, `main_root`, and
    every `WorktreeHeld` (path or branch taken, unfinished add, not a repository). A hold holds the
    approve as `withheld` does, with the hold's words. Measured once at park and held on the row,
    as `PendingApproval.measured` is for `publish_contract`, because the store is pure.
  - **The uncommitted-changes hold cannot be shown before the approve.** `read_checkout` asks no
    `status` on purpose: `status` runs the repository's `clean` filters, and no narrower question
    that sees a modified file avoids them (its docstring, **read**). So that hold stays where the
    launcher has it, after the press, inside `make_worktree`, and comes back as `held`. P1 listed
    it beside the others; it cannot join them without running the requester's filters unasked.
  - **`main_root` is shown because it is a claim.** For a linked worktree it is what the
    requester's own `.git` file names, and a session can aim that at a decoy (`worktree` module
    docstring, **read**). New Task accepts it because "the operator typed the directory"
    (`plan_worktree`); here nobody typed it, so the row shows it for the operator to judge. The
    read itself runs `rev-parse` and `worktree list`, which the launcher already runs on a
    session-writable directory before any press, and which "were not seen to run anything"
    (`read_checkout`). What changes is the trigger: an agent's call, not the operator typing.
  - The base commit is pinned: `NewWorktree.base` is the `HEAD` read at park, so a requester that
    commits while the request waits does not change what the operator approved.
  - *As built (sreq-3):* `AgentSession.measure_request` is a shell callback, set by
    `app._start_launch` beside `launch_requested`. `driver.AgentSession._park` awaits it for
    `request_session` only, before the `PendingApproval` exists, so the row never shows the
    request unresolved. An exception there becomes a `RequestHeld`. `app._measure_request` runs
    `launcher.read_checkout` on a worker, then `launcher.plan_worktree`, which is pure. The
    result goes on `PendingApproval.resolved` (`NewWorktree | RequestHeld`). No git runs for a
    request the handler would refuse without the shell, or under `--fake`; each is a hold (the
    park's order is below). The reading is kept in `AppState.request_reads` under the park's id,
    and only for a request that is not held. At release `app._plan_requested` plans again from
    it, purely, with the branch as released (S8), so an operator's edit to the branch is placed
    from the same reading. A missing reading, or one for another directory, refuses. No git
    runs between the approve and `make_worktree`. A hold is measured for the branch as parked,
    so editing the branch does not lift it. A hold from the launcher says "no worktree can be
    made from your checkout" once (`app._no_worktree`); New Task's wording is its own.
  - *The park's order, as built (sreq-projsettings, rev-sreq2 #5):* `app._measure_request`
    holds, before any git, on every refusal `bus.request_session` can make without the shell:
    the arguments (`stated`), the task's length, `ceiling_refusal` of the requester read live
    for the park's node (a sub-agent, no `cwd`, `AUTONOMOUS` now; since S19 not the asked rung), then
    `--fake`, then the links (S13). The open-request count is left to the release, since it
    reads the disk and changes while the call waits. Then, each under `worktree.untrusted`:
    `launcher.read_checkout`, `plan_worktree`, and `_project_hold` on the planned base. The git
    children at park are `read_checkout`'s `rev-parse` (twice for a linked worktree), `rev-parse
    HEAD` and `worktree list`; `ls-tree`; one `cat-file` per settings file; and before each,
    `untrusted`'s two `git config` listings (includes, then filter drivers).
  - *The pin, measured (sreq-basepin, **run**, real git in a scratch repository):* with no commit
    between park and approve, the worktree's `HEAD` is the commit read at park. A commit in the
    requester's checkout between the two refuses the launch, and nothing is made from either
    commit. `make_worktree` makes a worktree at `plan.base` only while the checkout's `HEAD`
    still names it (`launcher._checked`). A commit while the request is parked refuses the launch
    (lead's decision); the base never moves. The requester is told so in its own words
    (`app._make_requested`, sreq-refusalwords): "your checkout's HEAD moved after the request
    parked: it is no longer <base>, the commit the operator approved (now: <head>)". The row's
    base line says the same before the approve: "a commit made since refuses the launch rather
    than moving the base" (`ui.inbox.request_resolution`, sreq-public).
  - *No program the requester can write runs on the request path (sreq-hooks, sreq-untrusted;
    **run**, git 2.39.5, the builder session's own sandbox, scratch repositories; sreq-hooks
    gives that sandbox as "CLI 2.1.251" without naming the read, and 2.1.251 is the `claude` on
    PATH, not the SDK's bundled CLI that builds the sandbox).* Measured: a contained
    session can write `W/.githooks`, `W/.gitattributes` and `.git/info/attributes`, and the
    admin directory's `HEAD`, `index` and `gitdir`; it cannot write `W/.git`, `config`,
    `config.worktree`, `commondir` or `hooks/`. With git run plainly, on approve and never at
    park, a relative `core.hooksPath` ran `W`'s `reference-transaction` and `post-checkout`, a
    relative filter command ran a program the session committed, and a decoy repository's hooks and
    fsmonitor ran. As built, every git call on the request path -- `read_checkout` and
    `_project_hold` at park, `make_worktree` on approve, the orphan rule's `preflight` -- runs
    inside `worktree.untrusted`, which hands each child (as `GIT_CONFIG_COUNT` entries)
    `core.hooksPath=/dev/null`, `core.fsmonitor=false` and, for each filter driver git lists in
    that directory, empty `smudge`, `clean` and `process` with `required=true`. The launch takes
    that path when `LaunchSpec.from_request` is set (`_make_requested if spec.from_request`), not
    by the origin label, which is a label only. New Task's git is unchanged (R1: the operator
    typed the directory). Under `untrusted` the same probe leaves no marker in any variant
    (**run**).
  - *Every refusal on approve is in the requester's words (sreq-refusalwords).*
    `app._make_requested` makes one `make_worktree` call inside `untrusted` and chooses words by
    the fields the launcher sets, never by its sentences: a filter needed
    (`Untrusted.needed_filter`, from git's own failure line) refuses, as `REQUEST_NEEDS_FILTER`,
    whatever the outcome; `HEAD` moved refuses; uncommitted changes hold, with "commit or stash them and ask again"; a `status`
    git cannot read **refuses** (lead's decision; a request has no press that accepts changes, so
    a hold could never resolve); a branch or path taken since the park refuses, naming only the
    request's own. A checkout that has a driver configured and needs none launches. New Task's
    reasons are byte-identical.
  - *Includes (sreq-includeif; **run**, git 2.39.5, through the request path's own functions).*
    Measured without the include check: a decoy admin directory's
    `includeIf "onbranch:<branch>"` and the main repository's `includeIf "gitdir:**/worktrees/<branch>"` each brought in a smudge filter
    the listing on `W`'s branch did not see, and it ran on approve. As built, before every other
    child, `untrusted` runs `git config --show-scope --show-origin -z --get-regexp
    '^include(if)?\.'` in the same directory, and any include whose **scope** is not `global` or
    `system` fails the call unrun, naming the entry and its file and offering New Task: held at
    park, refused on approve. Judged by scope, not origin path, so the operator's nested global
    includes pass (measured: a file a global include brings in reports scope `global`). Cost: an
    operator who keeps includes in repository configuration cannot use requests from it.
  - *Project settings (sreq-projsettings, sreq-widen; fail-closed; the design, S22).*
    **Run** (sreq-projsettings, scratch repository inside the CLI's sandbox): a session can
    commit `.claude/settings.json` with `hash-object` and `update-index --cacheinfo` while the
    file never exists on its disk, and `worktree add` writes it into the new worktree, where the
    CLI loads it (`setting_sources` is unset). As built, `app._project_hold` lists the planned
    base's `.claude` and `.mcp.json` (`git ls-tree -r -t -l`) and reads each settings file
    (`git cat-file blob`), and `launchrequest.project_hold` holds the request when `.claude` is a
    link or a submodule; when any path under `.claude` is committed other than
    `settings.json`, `settings.local.json` and a plain `CLAUDE.md` (hooks, agents, skills,
    commands and anything a later CLI reads); or when a settings file is not a plain blob under
    256 KiB that parses as a JSON object whose top-level keys are all in `permissions` and
    `model` (`SAFE_SETTINGS_KEYS`), or `$schema` with a string value (`STRING_SETTINGS_KEYS`,
    cf-schema: the editor's JSON Schema pointer, which the Claude Code settings docs show and
    say nothing runs; **read**, not run). The words name the path or key and offer New Task. `CLAUDE.md`
    elsewhere is never listed. `.mcp.json` is listed and admitted, because every session runs with
    `strict_mcp_config` (**read**, `driver.AgentSession._options`). **Read**, not run: agent
    and skill frontmatter accept `hooks`, and skill and command `!` lines run as shell, checked
    against permission rules. pptmstr's own `HEAD`
    commits nothing under `.claude` and is not held (**run**, `git ls-tree`).
    **Run, relayed** (`scripts/probe_project_settings.py`, removed and in git history at `4fa82dc`; `cmd-20261125T005318Z-ed723bc0a071`,
    the SDK's CLI 2.1.300 per the init message, relayed, haiku, containment; Probe commands):
    under pptmstr's options
    a committed `SessionStart` hook ran outside any bwrap and saw the committed `env`, so
    rev-sreq2 #1 is confirmed live and this hold is what stops it. A skill's `!` line ran in
    another mount namespace and the SDK gate never saw it (only `Skill`, when called as a tool).
    Agent-frontmatter hooks are inconclusive. This hold is the design (S22). If a project needs
    requests it refuses, `disableAllHooks` is the next step (stopped the hook, kept the gate and
    `CLAUDE.md`, covers no non-hook key); dropping `"project"` from `setting_sources` stopped the
    hook and dropped `CLAUDE.md`, and `disableSkillShellExecution` was not tried. Known gaps says
    what the run did not settle.
- **S12 — a short dwell before `a` acts on a request row** *(proposed)*. `withheld` refuses a
  body never drawn, but an operator pressing `a` twice can approve the row above and then this one,
  drawn whole for one frame between. `command_view` answers the same hazard with `ARM_DELAY_S`
  (0.6 s). The request row's `a` waits as long after the row first drew whole. A finding the
  operator should see: `command_view`'s rows, the other act pptmstr runs as the operator outside
  the sandbox on an agent's word, have **no key at all** ("No key acts", its docstring). S2 keeps
  the keys by the operator's ruling; S4, S11's holds and this dwell are what stand in for the
  mouse-only press.
  - *As built (sreq-3):* `ui.review.withheld` asks two more questions of a request, on every
    approve route. A hold (`request_hold`) refuses as `REQUEST_HELD` with the hold's words. For
    the single approve only, the dwell refuses as `TOO_SOON` until `ARM_DELAY_S` (imported from
    `command_view`, so the two cannot drift) has passed since the body began an unbroken run of
    whole draws (`ReviewState.whole_since`). The inbox row's approve button is disabled on a
    hold.

### Layer (c): who may ask, and what comes later

- **S13 — links, in a later slice** *(proposed; reconciles P5 with des-wt O4 and Decided 12)*.
  - A request may name links, each made by the approval the way nl-1 makes them at launch
    (`LaunchSpec.links`, emitted at the announce; `app._link_intent`, **read**). Each is checked at
    park and again at release by `Snapshot.link_refusal_before` (**read**: it exists).
  - **What the requester may name: itself, or the peer at the other end of one of its own live
    links, by that link's name.** Never a session id. Discovery is the link (2026-10-17 proposal
    item 1; `dq-9c155bbf34f9` keeps it), and a tool that took any id and said why it could not link
    it would tell the requester which sessions exist and which run: a leak across channels by
    another route (Decided 12: "No leak across channels"). A refusal the reply carries is worded
    only from what the requester can already read.
  - **The operator may add any running session** by editing the row, as New Task's peer list
    allows. That is how "a new session can link arbitrary sessions" holds: arbitrary for the
    operator, bounded by its links for the agent. This narrows the operator's words for the agent's
    half, and is K4.
  - **Default when none is named: one link to the author.** In the direct route the author is the
    requester. In the steward route (S14) the request names the author as the peer of the steward's
    link that carried the brief. "The author usually", not always: a request naming links gets
    exactly those.
  - **The charter is the operator's.** `read_peer_messages` shows a charter behind the operator's
    mark (`channels.text`), and hands R7 rests on its being operator-written. A request carries no
    charter; the operator types one when editing the row, and a link approved without one has none.
  - *As built (sreq-4b):* `links` is a list; each entry is the name of one of the requester's
    own live links (its peer is linked) or `@self` (`launchrequest.SELF`), at most
    `MAX_LINKS = 8`. Omitted, it is one link to the requester; `[]` is none. **pptmstr names
    every link** (lead's decision; `launchrequest.link_name`: the branch's slug and a hash of
    the request id and index, the same at park and at release), so no name clash can tell the
    requester of a link it is not on, and the agent writes no name or charter. The operator adds
    any running session by editing the row with `{"session", "name"?, "charter"?}`; an object
    entry whose session the agent's own arguments (`_asked`) name, or any object entry when
    those cannot be read, is refused as the agent's. Links are resolved and checked by
    `launchrequest.resolve_links` with `Snapshot.link_refusal_before` at park (a hold, before
    any git) and at release (`bus.request_session`); the shell's charter and channel-listing
    refusals are asked in `app._launch_from_request`. A link the agent named is refused in words
    built from what it wrote, and a missing, closed or foreign link gets the same words; one the
    operator added is refused in one sentence (`OPERATORS_LINK`), with the reason in pptmstr's
    log. The steward route is not inferred: a steward names the author's link itself (S17).
- **S14 — the steward route is recommended, not required, and is framing only** *(decided by the
  operator: "Recommended", and S17)*. The briefing recommends that a coordinator's brief reach
  `request_session` through the steward as an R2-shaped write request (hands record). That is the
  whole of the route: no code path names, detects or checks the steward, the tool and its
  handling are the same whoever calls it (S17), and nothing refuses a direct request. In a later
  slice the row says "task identical to w-…" by `writematch`, which exists for hands R4
  (**read**); that match compares the call's string arguments with the open write requests the
  store holds for the caller's session (`writematch.parked_match`, `open_write_requests`), and
  asks nothing about the caller's role.
  - *As built (sreq-6c, sreq-public):* for a request the row compares `task` alone, by
    equality, not containment (`writematch.task_match`): "task identical to <id> from the lead
    of <peer> on #<channel>" only when `task` equals an open write request's text byte for byte
    and is non-empty, "task differs from ..." with the diff otherwise, and "task is the text of no
    write request open for this session" when none matches. The task is compared as given, not
    stripped. **The match follows the kept edit** for every tool, request or not, so it describes
    what the approve sends (hands R4 included): with a draft the line reads "as edited, ...", and
    a draft that is not valid JSON says no write request is matched. The inbox row and DETAIL
    draw the same public functions (`ui.inbox.write_request`, `request_resolution`).
- **S15 — no mandate record yet** *(proposed; answers the task's question on mandate P3)*. P3 says
  build a mandate "when a coordinator first gets a power that has to be refused". S7's refusals
  are fixed rules about the requester's own session, not a scope the operator grants per
  coordinator, and every launch is approved singly by the operator (S4). Nothing needs a
  per-coordinator refusal yet. **The trigger is the first launch that is not a single operator
  approve**: the research mode, or any batch or auto-approval of requests. That is when S8's
  `approval` gains a variant naming the mandate it was admitted under.
- **S16 — the research mode is left open, not designed** *(proposed)*. Nothing in (a) assumes an
  operator: `approval` is a union, the ceilings are one function of (requester, arguments), and
  the gate arm is one line in `classify`. A research mode would add a policy that admits a
  request within a mandate's ceilings and an `approval` variant for it, and change no file format.

## Open: the iteration knobs

Each says what this design does until someone changes it.

- **K1 — sync or async.** Sync (S3). Async moves `request.json` to the call, adds an obligation
  kind and its keys, and returns the outcome through `read_pending`; S8's format is unchanged.
- **K2 — which batch forms skip a request.** Both (S4). Letting `A` (one agent's batch) pass a
  request would lose S4's stamp, since a batch sends `unread=True`; it would need an `approval`
  variant of its own.
- **K3 — whose checkout is the base.** **Settled (cf-k3, the lead's decision, 2026-11-25):
  the request may name it.** An optional `repo`, the absolute path of a git checkout's top
  level, is the checkout the worktree is made from; omitted, it is the requester's recorded
  `cwd`, as before. Why: in the operator's dogfood run the steward ran in `~/Source/steward`,
  which is no repository, so the route coordinator → steward → launch could not start a session
  on `~/Source/example-project`, and the operator said "This is dumb. I want the steward to
  create that session." (**relayed** by the coordinator: brief A1,
  `/home/wreel/Source/coordinator/feedback/2026-11-25-coordinator-dogfood.md` §1, which this
  builder did not open). *Why not an operator-set allowlist of repositories* (the brief's
  alternative): the operator already approves every launch on a row that shows the repository,
  and an allowlist adds a configuration surface for no extra protection -- the operator's own
  question was "why restrict if the user can intervene?" (**relayed**). The author's `cwd`
  through a link (the earlier second option) is not built.
  - *R2 holds.* `repo` names a source, never a destination: pptmstr still places the worktree
    under `~/.pptmstr/worktrees/<repository>/<slug>` (`worktree.place`), and `cwd`, `path` and
    `directory` are still refused by name (`launchrequest._NOT_CARRIED`, whose words now point
    at `repo`).
  - *As built:* `launchrequest.Asked.repo`; `launchrequest.checkout_of(requester, asked)` is the
    one place the checkout is chosen, used by `app._measure_request` at park and by
    `bus.request_session` for `Team.plan_requested` at release. A requester with no `cwd` that
    names a `repo` is no longer refused by `ceiling_refusal`; one that names none is told to
    name one.
  - *Refusals (the two clauses about `~/.pptmstr/worktrees` are superseded by the 2026-12-04 revision below):* a `repo` that is not one absolute path on one line (`stated`, at park and at
    release); at park, before any git, one that resolves into `~/.pptmstr/worktrees`
    (`app._inside_worktrees`, links followed); after the read, one git does not answer for as a
    checkout's top level -- no repository, a bare repository, a subdirectory -- or whose
    top level git resolves into those worktrees (`app._unusable_repo`). A requester's own `cwd`
    in no repository is held with words that name `repo` (`app._no_repository`), not New Task's
    "clear the branch"; its `cwd` may still be any directory of its checkout.
  - *Every hold meets a named repository as it meets `cwd`.* The repository is not the
    requester's but the requester chose it, so it is treated as untrusted exactly as `cwd` is:
    the park's `read_checkout` and `_project_hold`, and `make_worktree` on approve, run in it
    inside `worktree.untrusted`, with the include, filter, hook and project-settings holds.
    **Run** (`tests/test_launch_requests_repo.py`, real git in scratch repositories): a named
    repository's relative `core.hooksPath` hooks run nothing on approve (and do run when made
    from without `untrusted`), its committed smudge filter runs nothing and refuses, its own
    `includeIf` and its committed `.claude/settings.json` hold at park, and every git child the
    park starts runs in it under the guard.
  - *The row* says, first, which checkout the worktree is made from: "made from the checkout
    the request names as repo, yours to judge" as a warning when it was named, and "made from
    the requester's own checkout" otherwise (`ui.inbox.request_said`). The base is that
    checkout's `HEAD` read at park and pinned, as before; `main_root` stays a claim.
  - *An operator's edit of `repo` is followed* (S21, which supersedes the `cf-k3` refusal of
    that edit). The edited checkout is re-read with the park's own holds before the approve, the
    row shows that reading, and `_plan_requested` plans only from it, so no git runs between the
    approve and `make_worktree` (S11).
  - **Revised 2026-12-04** (`feat/easy-spinoff`; the reasons and what was run are in
    [`2026-12-03-spinning-off-a-session-is-one-approval.md`](2026-12-03-spinning-off-a-session-is-one-approval.md)).
    The refusals above are now these, and the text above them is what they replaced:
    - *`repo` inside `~/.pptmstr/worktrees` is not refused.* `_inside_worktrees` is no
      longer a hold at park or in `_unusable_repo`. A linked worktree, one pptmstr made
      included, is a checkout like any other, and `app._worktree_as_repo_hold` judges its
      `main_root` claim from both sides: the main repository git's common dir names must
      list the worktree among its worktrees, and one under the root must stand at
      `<root>/<basename of main_root>/` (where `worktree.place` puts a worktree of that
      repository). Neither is evidence of the main repository, so no program runs on either
      answer (`worktree.untrusted`) and the row still shows the repository as a claim; the
      residual is Known gaps' R1. The remedy it offers is the stacking route: `repo` the
      main repository, `base` the branch the worktree holds.
    - *`base`* (optional) is a branch or commit of the main repository of the named
      checkout: one name, at most 200 characters, no whitespace or control characters, no
      leading dash. It is resolved with `rev-parse --verify --end-of-options <base>^{commit}`
      (`worktree.resolve_base`, the check `preflight` makes) under `untrusted`, pinned as a SHA
      at park and shown on the row. With a `base`, git runs in `main_root` (a pinned SHA does
      not depend on the checkout's state), and neither the HEAD-moved check nor the
      uncommitted-changes check is asked: they describe a checkout's HEAD, which was not the
      base. That is what lets `repo=~/Source/imfeel, base=feat/foundation-and-demo` stack on a
      branch the main checkout is not on. A released `base` that differs from the one read at
      park is refused.
    - *`directory`* (optional, instead of `branch`) starts the session in an existing directory
      and makes nothing; it supersedes S1's and R2's "no path" for this mode (the operator's
      2026-12-02 ruling) while `repo` stays a source and never a destination. It is an
      absolute path spelled as its realpath (a link, `..` or a trailing slash is held and the
      real path named), refused with `branch`, `repo` or `base`. Holds, in order: it exists
      and is a directory; `_below_requester` of the directory, its checkout root and the main
      repository it claims; the read under `untrusted` (`detect` and HEAD only, no worktree
      list); a directory git does not place (`Unclassified`) is held; the own-repository
      holds; the project-settings hold read from `lstat` and `O_NOFOLLOW` reads of
      `<directory>/.claude`, again at the release since there is no snapshot. A live session
      already in the directory is a warning on the row with the remedy "a worktree instead",
      not a hold (the lead's default, reversible; one `RequestHeld` in `_measure_in_place`).
      The row says what a contained session can write in a main checkout, which is the
      record's reading and not measured.
    - *One planner, one row line.* `launcher.plan_worktree` was already what New Task,
      `_measure_request` and `_plan_requested` all call; it now takes the base from the read,
      and `plan_launch(read, branch)` sends an empty branch to `InPlace`. Tests give the same
      plan for the same inputs on both routes. The row's first line is `plan_said`: repository,
      base SHA, placement path and policy (`inbox.request_said`). New Task has no `base` field
      and shows no in-place line for an empty branch: each is new UI, the operator's call.
    - *Holds are values.* `model.RequestHeld(reason, kind, remedy, line, plan)`, with
      `HoldKind` (`REFUSED`, `NO_CHECKOUT`, `BELOW_REQUESTER`, `WORKTREE_AS_REPO`, `OWN_REPO`,
      `IN_USE`, `UNCOMMITTED`, `BASE`, `PROJECT`, `UNREAD`, `UNAVAILABLE`) and a remedy that is
      `Edit(label, set, approves)`, `ReadAgain` or `ByHand`; `kind` has no default, so each of
      the call sites was reviewed. The row draws "held: <one line>" with the remedy as its own
      button beside Approve. Branch or path taken and uncommitted tracked changes are now shown
      at park (`app._park_holds`: `preflight` and `status`, both under `untrusted`; the
      remedies are "use branch `<b>-N`", the next free slug up to eight tries, and `base`
      naming the checkout's branch or SHA), and `_make_requested`'s "taken after the request
      parked" no longer words a branch that existed before. Project-settings, include and
      needs-filter holds keep no remedy but New Task (S22 stands).
    - *Own repository, autonomous.* The hold keeps its plan, and its remedy is the pure edit
      "approve at permissive" (`launchrequest.highest_allowed`, which reads the same predicate
      as the refusal, `holds_own`): one press edits `policy` and approves, keeps S4's dwell, and
      the release asks again. It is also offered, as a second button, "approve as a separate
      clone: own .git, returns by fetch" (`checkout=clone`, an operator argument: the schema
      does not carry it, a requester that guesses it gets a row showing the clone, and a clone
      of anything but pptmstr's own repository, located from where pptmstr is and never from the
      request's string, is a hold). `worktree.clone_checkout` runs under `untrusted`:
      `preflight`, then `git clone --no-hardlinks --no-checkout -- <source> <path>` and
      `git checkout -b <branch> <sha>`, placed where a worktree of that repository would be,
      with only that child allowed the `file` transport. The clone is a `MainCheckout`, so the
      session's sandbox gains no shared git directory. The requester's reply names
      `git fetch <path> <branch>:<branch>`, run in the original by the operator or the
      steward, never plain git in the clone. It is offered and not the default because M1 is
      unmeasured (Known gaps).
- **K4 — link defaults.** One link to the author when none is named (S13); the agent names peers
  only through its own links. Alternatives: no default link; the agent names any session it was
  told of, with refusals the operator alone sees. *Unchanged by the 2026-12-04 revision:* a
  request with `base`, in place, or as a clone resolves its links in the same
  `launchrequest.resolve_links` and is checked at park and again at release, and the
  requester is told the links of a `Launched`, `LaunchedClone` or `LaunchedInPlace` outcome
  alike (`bus._launch_recorded`).
- **K5 — the count.** 3 per requester that are not at rest (`launchrequest.MAX_OPEN`, S7's
  as-built notes): a closed or detached session, a final one, and an idle one (`AWAITING_INPUT`
  with nothing in flight) do not count; `FAILED` and `RATE_LIMITED` do. What the right
  allowance is remains unmeasured.
- **K6 — the dwell.** `ARM_DELAY_S`'s 0.6 s (S12).
- **K7 — a park unanswered for six hours.** Aborted as any park is, and nothing is recorded
  (S8). Async
  would remove the limit; a longer limit for this tool alone is the other choice.

## Not doing

- Any agent-callable git, or any path an agent names (S1).
- Grants (S7). *Superseded 2026-11-29 (S19):* "a rung above the requester's without
  containment, or less containment"; the level decides the sandbox.
- A charter written by an agent (S13).
- A mandate record (S15), and the research mode (S16).
- Retiring or replacing the requester: successors are out of scope by the operator's ruling.

## Build plan

Slice 1 is the smallest end-to-end path (tool → record → plain row → launch → outcome). For
`sreq-1` to `sreq-3`, which are built, the file lists are the files each one wrote, as its result
reports them. The rest are from reading, and each builder confirms them. The board orders exact
paths, so shared files are ordered by `depends_on`.

| # | Task | Writes | Waits on | Must not break |
|---|---|---|---|---|
| **sreq-0** | Record S17 and S18, revise S14 to agree, answer whether a parked request survives a restart or a resume (under S3), and this table's sreq-0 and sreq-5 rows | this file | none | "The record states only what the operator decided or what the code shows, and marks each claim run, read or relayed." |
| **sreq-1** | Slice 1: S3–S10. The tool and handler (refusals S6, S7 without the count), the gate arm and its own refusal sentence (S5), the `seen_at` and request-id stamps (S4), the batch hold (S4), the shell callback (S9, as built), the shell's launch from a request and its outcome (S9), the record's `request.json` and `outcome.json` (S8) | `pptmstr/launchrequest.py` (new, pure), `pptmstr/launchrequestfile.py` (new), `pptmstr/bus.py`, `pptmstr/gate/tools.py`, `pptmstr/gate/classify.py`, `pptmstr/driver.py`, `pptmstr/app.py`, `pptmstr/ui/review.py`, `pptmstr/ui/inbox.py` (one line), `tests/test_launch_requests.py`, `tests/test_gate.py`, `tests/test_review.py`, `tests/test_bus.py` | none | "No session starts from a request but by the operator's single approve on its row, and none gets a rung above its requester's, less containment, or a grant." |
| **sreq-2** | The count (S7) and `denied.json` from `ApprovalResolved` (S8); no start-up read was needed (S3) | `pptmstr/launchrequest.py`, `pptmstr/launchrequestfile.py`, `pptmstr/bus.py`, `pptmstr/app.py` (the shell's observer), `tests/test_launch_requests_count.py`, `tests/test_launch_requests.py` (harness) | sreq-1 | "The count is derived from records and nodes, never stored." |
| **sreq-3** | The row's resolution and holds (S11) and the dwell (S12) | `pptmstr/model.py` (`RequestHeld`, `PendingApproval.resolved`), `pptmstr/driver.py` (`measure_request`), `pptmstr/app.py` (`_measure_request`, `request_reads`), `pptmstr/ui/inbox.py`, `pptmstr/ui/review.py`, `tests/test_launch_requests_row.py`, `tests/test_review.py`, `tests/test_launch_requests.py` (harness) | sreq-1 | "No git runs for a request but `rev-parse` and `worktree list` before the approve, and a hold blocks the approve." |
| **sreq-4** | Links (S13) | `pptmstr/launchrequest.py`, `pptmstr/bus.py`, `pptmstr/app.py`, `tests/test_launch_requests.py`, `tests/test_link_wiring.py` | sreq-1, sreq-3 | "A requester learns nothing about a session it is not linked to." |
| **sreq-5** | The briefing: the tool, the steward route recommended, the S5 sentence's advice, and the launched lead's check-in on its link, a status line by default and confirm-first when the brief asks (S14, S18, des-wt R7) | `pptmstr/templates.py`, `tests/test_templates.py` | sreq-1 | "The briefing names only tools this build offers, and never calls a request pre-approved." |
| **sreq-6** | The steward match on the row (S14) | `pptmstr/writematch.py`, `pptmstr/ui/inbox.py`, tests | sreq-3, sreq-5 | "The row says a task is identical to a write request only when it is, byte for byte." |
| **rev-sreq** | Review sreq-1 against S4, S5 and S7, with adversarial inputs: a model-written `_seen_at`, an edit raising the rung, a batch over a request | — | sreq-1 | — |

On the board, `sreq-4`, `sreq-5` and `sreq-6` are `sreq-4b`, `sreq-5c` and `sreq-6c`, each
built. The tasks after them, each named in the note it wrote (its result on the board lists its
files):

| Task | What is true because of it | Note |
|---|---|---|
| `sreq-fix1b` | no `AUTONOMOUS` requester or asked rung; cap is the smaller; unknown `_` keys refused | S7 |
| `sreq-stamp` | every release but the single approve carries `_seen_at` False | S4 |
| `sreq-basepin` | the pinned base, measured | S11 |
| `sreq-hooks` | the request path's git runs under `worktree.untrusted` | S11 |
| `sreq-orphan` | a request that provably launched nothing stops counting | S7, S8 |
| `sreq-refusalwords` | every refusal on approve in the requester's words | S11 |
| `sreq-public` | row and DETAIL share drawing; R4 follows the kept edit; base-line wording | S11, S14 |
| `sreq-untrusted` | `LaunchSpec.from_request`; depth 1 at the gate | S5, S11 |
| `sreq-resume` | depth 1 survives a resume | S5 |
| `sreq-solobrief` | the requested session's section; solo unchanged | S18 |
| `sreq-projsettings` | committed project settings hold; the park's order | S11 |
| `sreq-includeif` | includes outside global and system scope refused | S11 |
| `sreq-oneplan` | the plan computed once and recorded | S8, S9 |
| `sreq-widen` | anything under `.claude` but the settings and `CLAUDE.md` holds | S11 |
| `sreq-probe2` | the stamp probe covers an operator-added link object | Probe commands |
| `sreq-slash` | a task whose first non-whitespace character is `/` refused, at park and at release | S6 |
| `sreq-slash2` | leading Cf and Zs characters skipped too; the tool description and the briefing state the rule | S6 |
| `cf-k3` | a request may name the checkout its worktree is made from (`repo`) | K3, S6 |
| `cf-ceiling` | any rung may be asked for; one above the requester's is contained (the second half superseded 2026-11-29: the level decides the sandbox) | S19, S7 |
| `cf-seed2` | the briefing: brief B, the rung rule as built, a lead's own worktree inside its sandbox | S19, S20 |
| `cf-row-contained` | the row and DETAIL say the rung and whether it is sandboxed; a rung moved since park that changes it refuses the launch (the refusal moot since 2026-11-29) | S19 |
| `op-resume-contained`, `op-sticky-fix`, `op-unreadable` | a resume keeps a request's containment; an unreadable file resumes sandboxed and cannot request (the sandbox parts superseded 2026-11-29; "cannot request" stands) | S19, S5 |
| `cf-r7-note` | S1's R7 line corrected; S20 recorded | S1, S20 |
| `op-repo-edit` | an operator's edit of `repo` is re-read and followed | S21, K3 |
| `op-nomemory` | an unattended session's auto memory is off, and it is told where lessons go | S23 |
| `wt-skill`, `wt-board`, `wt-brief` | the `pptmstr-worktrees` skill; `all-writers:<prefix>`; the briefing names both | S20, des-wt D1 |

`sreq-gate2` is the final gate. The board is the authority on order.

## Probe commands

Each needs a logged-in CLI, which the builders' sandbox lacks, so each was asked of the operator
with `request_command`. None is readable by this record's builder (`read_commands` shows a
command only to the agent that asked and to the lead), so a verdict below is **relayed** from
the lead's reading of the output.

- `cmd-20261125T020554Z-4f5168a1a915` — `.venv/bin/python scripts/probe_request_stamps.py`
  (removed; in git history at `4fa82dc`) (sreq-probe, with sreq-probe2's link edit). Run by the operator on 2026-11-25: exit 0, 17.8 s,
  `claude` on PATH 2.1.251 (the script's `claude --version`, `_cli_version`), `claude_agent_sdk`
  0.2.167, model haiku, `Policy.STRICT`. The verdict was taken on the CLI the SDK spawned, not the
  one on PATH, and this probe did not print that CLI's version: 2.1.300 is likely (it is the
  `__cli_version__` the installed 0.2.167 bundles, read 2026-11-25), but it was not measured in
  this run. **Verdict (relayed,
  lead read the output; recorded by sreq-probe-verdict):**
  - On all three calls, through the real gate and `updatedInput`, the handler received
    `_seen_at` (a float), `_request_id`, `_asked` (a dict), `_edited` (False on call 1, True on
    the two edited calls), `_called_at` and `_from`. The script printed "Every stamp reached the
    handler on every call: True".
  - Call 3's operator edit added a `links` array holding one object, `{"session": …, "charter":
    …}`. The script printed "The link object reached the handler unchanged: True".
  - So a float, a bool, a nested object, a list and an edit-added array of objects all reach a
    `request_session` handler through `updatedInput` on these versions.
  - **Not covered.** All three handler replies were "No session was started. This window plans
    no worktree for a request.": the probe sets no `plan_requested` (added by `sreq-oneplan`),
    so the stub launcher was reached 0 times and the launch path was not exercised live. The
    gap is the probe's, not the CLI's. Whether the CLI drops null-valued keys was not asked,
    because no null was sent (`sreq-stamp` stamps False; S4's False stamp holds whichever way
    that goes). S11's park-time read was not exercised.
- `cmd-20261124T233940Z-cc544543f696` — the same script, asked by sreq-probe. **Superseded** by
  the run above: inconclusive, because its approve was refused by the 0.6 s dwell (S12)
  (relayed).
- `cmd-20261125T005318Z-ed723bc0a071` — `.venv/bin/python scripts/probe_project_settings.py`
  (removed; in git history at `4fa82dc`) (asked by sreq-projsettings). Six variants: a committed `SessionStart` hook and `env` under
  pptmstr's options, under `setting_sources=["user", "local"]`, and with `disableAllHooks`
  (whether the hook runs and in which mount namespace, whether the SDK `PreToolUse` callback
  still fires, whether `CLAUDE.md` loads); and (sreq-widen) an agent with frontmatter hooks, a
  skill's `!` line invoked as `/probe-skill`, and the same skill through the `Skill` tool, each
  dropping a marker that records its mount namespace. Run by the operator on 2026-11-25: exit 0,
  35.7 s, the SDK's CLI 2.1.300 (`claude_code_version` from the session's init message, so the
  CLI the SDK actually ran; relayed). It does not contradict the stamp probe's 2.1.251, which is
  the `claude` on PATH. Model haiku, pptmstr's containment settings; the `claude_agent_sdk` version was not
  relayed. **Verdict (relayed, lead read the output; recorded by sreq-psprobe-verdict):**
  - `as_pptmstr` (`setting_sources` unset): the committed `SessionStart` hook **ran outside any
    bwrap**, in the probe's own mount namespace, and the committed `env` value reached it
    (`"from-committed-settings"`). The SDK `PreToolUse` gate fired for Bash. `CLAUDE.md` loaded.
    This is rev-sreq2 #1 confirmed live: a committed settings file runs a program unsandboxed.
  - `no_project` (`setting_sources=["user", "local"]`): the hook did not run; the gate fired;
    `CLAUDE.md` did **not** load.
  - `disable_all_hooks`: the hook did not run; the SDK gate **still** fired for Bash;
    `CLAUDE.md` loaded.
  - `agent_hook`: no marker, and the gate saw `Agent`. The reply says the agent was still
    running in the background when the session ended, so this is **inconclusive**, not a
    negative.
  - `skill_shell_direct` (a `/probe-skill` prompt): the `!` shell ran in another mount
    namespace, with the committed `env` unset. The script reads "another namespace" as inside
    the sandbox; it does not check that the namespace is bwrap's. The SDK gate saw **nothing**:
    a skill's `!` line is not gated by pptmstr.
  - `skill_shell_tool`: the same, and the gate saw `Skill`.
  - **Not settled by this run.** Agent-frontmatter hooks (above). The committed `env` block's
    effect on the CLI process itself (only the hook's process was observed), and `apiKeyHelper`,
    `statusLine` or any other key that runs a program without going through hooks: none was
    committed. Skills under an uncontained requester: every variant ran under containment.
    n=1 per variant.

## Known gaps

Accepted costs and open items, as built. Each is a decision or an unmeasured question, not a
defect someone is fixing.

- **Filter and LFS checkouts are refused.** A checkout that needs a filter driver to check out
  or to read its status cannot use requests (S11); a driver configured and not needed is fine.
- **Projects that commit agents, skills, commands, hooks, rules or output styles under `.claude`
  hold**, as do committed settings with any key but `permissions`, `model` and a string
  `$schema` (S11). This is the design (S22), and the only thing that stops a measured escape:
  the project-settings probe
  (`cmd-20261125T005318Z-ed723bc0a071`, the SDK's CLI 2.1.300 per its init message, relayed;
  Probe commands) ran a
  committed `SessionStart` hook outside any bwrap under pptmstr's own options (rev-sreq2 #1,
  confirmed live). The hold is not narrowed without a replacement that stops that hook.
- **Committed `permissions.allow` is admitted.** Safe today because pptmstr's gate denies first;
  but a skill's `!` lines are checked against permission rules, not the gate (the same probe:
  the SDK gate saw nothing for `/probe-skill`'s `!` line, and only `Skill` through the tool), so
  if the hold is ever narrowed to admit skills, the two must be judged together.
- **The next step for project settings, if a project needs requests the hold refuses, is
  `disableAllHooks`** (S22), with these facts from the same run (n=1, as relayed): `setting_sources` without `"project"` stopped the hook and **dropped `CLAUDE.md`**;
  `disableAllHooks` stopped the hook and **kept both the SDK `PreToolUse` gate and
  `CLAUDE.md`**. Neither cost is settled for the rest: `disableAllHooks` does not cover the
  `env` block, `apiKeyHelper`, `statusLine` or any key that runs without hooks, and the run did
  not test `env`'s effect on the CLI process itself. Whether `disableAllHooks` also turns off
  hooks the operator relies on was not asked (unmeasured). `disableSkillShellExecution` was not
  tried. Skill `!` shell ran sandboxed in this run, under containment; an uncontained
  requester's skills were not tested. **Agent-frontmatter hooks are unsettled**: the
  `agent_hook` variant ended with the agent still running in the background.
- **The operator's own global `includeIf` residue.** A conditional include in the operator's
  global or system configuration that brings in a filter only for the new worktree is not
  emptied. It is the operator's driver, so nothing a requester wrote runs, but "`untrusted` runs
  no filter" is not literally true.
- **The main checkout's `settings.local.json` is inherited.** In a linked worktree the CLI also
  reads `settings.local.json` from the main checkout's root (**read**, Claude Code docs), so a
  requested session inherits the operator's local allow rules there. It is not committable, so
  the hold cannot see it; whether a contained requester can write that `.claude` directory is
  **unmeasured**.
- **Depth 1 survives a resume only as a strong default.** The mark lives in the session file,
  which `sessionfile` calls decoration, never evidence. A failed write at launch, a hand-edited
  or deleted file, or another config directory reads as False, and the resumed session can
  request again. An unreadable file reads as True since `op-unreadable` (S5's note), so it fails
  closed; failing closed on a missing key would show an operator's session the wrong refusal.
- **A requested session with several links checks in on each** (S18).
- **`driver._system_prompt`'s docstring is slightly stale for a resumed requested session**: its
  paragraph on a resume with no append does not mention that a requested session, solo included,
  always has one (its section).
- **The live launch path is unexercised.** The stamps and an edit-added link object were run
  through a live CLI (`cmd-20261125T020554Z-4f5168a1a915`, SDK 0.2.167 and the CLI it spawned,
  whose version that probe did not print; the 2.1.251 it printed is the `claude` on PATH; Probe
  commands), so the gate's numeric, boolean, nested and edited-array values reaching the handler
  is measured, not open. The project-settings probe ran the CLI's handling of committed
  `.claude` files (`cmd-20261125T005318Z-ed723bc0a071`), not pptmstr's hold. Nothing else was:
  no real approve has launched a session, and every
  other gate, launch and settings claim above is shown by unit tests, stubs and
  scratch-repository git. Whether the CLI drops a null-valued key is unmeasured and moot while
  the gate stamps False.
- **`main_root` is a claim, and a worktree named as `repo` is judged on it (R1,
  2026-12-04).** A linked worktree's `.git` pointer and its admin directory's `commondir` are
  the only things saying which repository it belongs to. `app._worktree_as_repo_hold` asks the
  claimed main repository whether it lists the worktree, and, under the worktrees root, whether
  the worktree stands where `worktree.place` would have put one of it (a weak anchor: a decoy
  only has to take the name). Neither is evidence, no program runs on either answer, and the
  row shows the repository as the requester's claim; what is left is the operator's own later
  git in a worktree made from a decoy. A contained session cannot write `W/.git` by the 11-24
  record's measurement in the builder session's sandbox, which is not a session pptmstr
  launched (M2, below, is whether `Bash` can on the CLI the SDK spawns). It is the residual of
  naming a decoy main checkout as `repo`, which was never held. A request that runs git in
  `main_root` for a requester sitting in a linked worktree and omitting `repo` is judged
  `_below_requester` of the claimed main repository too (`_claimed_main_below`), but a real
  repository does not reach that case, so it is tested and not exercised.
- **The clone for pptmstr's own repository is offered, not the default, because M1 is
  unmeasured.** M1: can a contained session replace `<clone>/.git` as a directory entry
  (`mv`, `rm -rf`, `mkdir`, then plant `config` and `hooks/`)? If it can, the operator's later
  `git fetch` or `git status` in the clone runs the session's config, and the clone buys
  nothing against that channel; the clone's remedy (`app._own_hold`'s `clone`) is then removed
  and the own-repository hold stays with its rung remedy. The probe is built
  (`scripts/verify_worktree_containment.py --only clone --base <scratch>`, arm M, `m1`..`m6`)
  and was never run: it needs a logged-in CLI and is the operator's. The row says so
  wherever it offers or shows a clone. Also unmeasured: a real clone's cost (pptmstr's
  `.git` is about 100 MB and the clone is `--no-hardlinks`, a copy, because a hardlinked clone
  let an in-place write corrupt the original and `--shared` ties the clone to the original's
  `gc`; the disk was at 97%), and M2, M3 (`status` under `untrusted` at park on a large
  repository, against `_QUERY_TIMEOUT`) and M4 (which settings files the CLI loads from above
  an in-place subdirectory: only `<directory>/.claude` is read).
- **`FAILED` counts toward the cap, on purpose.** See K5 and S7's as-built notes: a failed
  session's client may still answer, and the operator's rule ("closed, or idle with its result
  delivered") does not cover it. A decision, recorded where `at_rest` is.
- **A request in place that left no outcome counts for ever.** `PlannedInPlace` leaves nothing
  on disk for `launched_nothing` to test, and nothing else identifies the session it would
  have started (S7's orphan note). It is a leak of one place of three per such crash, left so
  that no started session is ever uncounted.
- **A held request's "HEAD moved" has no refresh remedy.** A default base is pinned at park and
  a commit while the request waits refuses the launch, as before; the hold is seen only after
  the press, so no remedy can sit on the row beforehand. Re-asking is the way; a `base`
  names a commit and has no such window. Not built.
- **New Task has no `base` field and shows no in-place line.** Both are new interface, and
  the operator's to ask for; the plans are equal at the planner (`plan_launch`), so a request
  and New Task cannot disagree about one, but the dialog does not offer either.
- **A resumed requester is told which parameters changed; the live CLI was not re-measured.**
  `driver.tools_change_notice` names the parameters added, removed, changed and made required
  or optional, from `SessionFile.tool_shapes`, and sends only their schemas; a file with
  digests only, a tool with no recorded shape, or a change outside the parameters gets the
  full definition as before (A6). A6 measured on CLI 2.1.300 that a resume replays the
  definitions the conversation loaded and a `ToolSearch` reload does not refresh them. Whether
  the CLI re-advertises the new definitions on resume, and whether a model then calls the tool
  by them, were not run, and no live resume was made for this change.
