# Effort is chosen per session and per role

**Dated:** 2026-11-20 · **Status:** design, not built; nothing boarded. Every R below is the team's
proposal, written in an unattended round, and none is the operator's decision until the operator
reads it. · **Found by:** inventory item F2 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md);
the research brief `~/Documents/2026-11-02-a-team-is-priced-by-its-roles.md` (a brief, not a
decision). · **Evidence:** working tree of `feat-coordinator-and-bug-fixes` on 2026-11-20 (HEAD
`a28f951`, other tasks mid-edit). The SDK facts in §1 are **read** from the installed package
(`claude_agent_sdk` 0.2.167, bundled CLI 2.1.300, under `/home/wreel/Source/pptmstr/.venv`, which
is what this worktree's `.venv/bin/python` imports) and from Anthropic's docs fetched today; the
CLI's `--help` was **run**. Tree claims are **read** and cited by symbol. No session was launched
and nothing was measured: whether a set effort reaches an agent is the first build task, not a
finding. · **Builds on:** [`2026-08-22-session-controls-and-the-mode-dial.md`](2026-08-22-session-controls-and-the-mode-dial.md)
D6 (launcher effort is buildable; label it for reasoning depth; a default changes argv; coupled to
`thinking`), and [`2026-08-21-the-board-takes-an-agents-word-for-what-it-will-touch.md`](2026-08-21-the-board-takes-an-agents-word-for-what-it-will-touch.md)
§3 (per-role effort is a probe before it is a lever).

## What was asked

The operator, 2026-11-20: "I also want the effort level as available on new tasks."

The inventory reads that as an effort control beside the model in New Task, and `Role` gaining the
effort it lacks so built-in roles can name a model and an effort each.

## 1. What the SDK and the CLI accept (read)

**For a session: yes, as `ClaudeAgentOptions.effort`.**

- `claude_agent_sdk/types.py`: `EffortLevel: TypeAlias = Literal["low", "medium", "high",
  "xhigh", "max"]`, and on `ClaudeAgentOptions`, `effort: EffortLevel | None = None`, documented
  "Controls how much effort Claude puts into its response. Works with adaptive thinking to guide
  thinking depth."
- `_internal/transport/subprocess_cli.py` (`_build_command`): `if self._options.effort is not
  None: cmd.extend(["--effort", self._options.effort])`. None puts nothing in argv. A string only:
  an `int` would reach `cmd.extend` and fail.
- The bundled CLI's `--help` (run): `--effort <level>  Effort level for the current session (low,
  medium, high, xhigh, max)`.
- No control request changes it mid-session. `ClaudeSDKClient` has `set_permission_mode` and
  `set_model` and no `set_effort`; 2026-08-22 D6 still holds. The CLI has a `get_settings` control
  request whose reply carries `applied.effort` ("after env overrides, session state, org caps and
  model-support downgrades") and an `apply_flag_settings`, but the Python SDK wraps neither.

**For a sub-agent definition: yes, as `AgentDefinition.effort`.**

- `types.py`, `AgentDefinition`: `effort: EffortLevel | int | None = None`.
- `client.py` (`ClaudeSDKClient.connect`) and `_internal/client.py` send each definition as
  `{k: v for k, v in asdict(agent_def).items() if v is not None}` in the `initialize` request, so a
  None effort is absent from the wire and a set one is sent as given.
- The CLI's schema for an `initialize` agent (read from the bundled binary's strings):
  `effort: union(enum(low..max), int).optional()`, described "Thinking effort: `low`, `medium`,
  `high`, `max`, or an integer." The integer is an internal budget; this design never offers it.

**How the CLI resolves them** (Claude Code docs, `model-config` and `sub-agents`, fetched
2026-11-20; quoted where the wording matters):

- Session, first that applies: `CLAUDE_CODE_EFFORT_LEVEL`; a level picked in the session
  (`/effort`, `applyFlagSettings()`); `--effort`; the operator's settings (`modelSettings` per
  model, then `effortLevel`); the model's default.
- Sub-agent: `CLAUDE_CODE_EFFORT_LEVEL` beats everything. Below it, the Agent tool call's own
  `effort` parameter "overrides the `effort` field and stays in effect when the subagent is
  resumed", then the definition's `effort`. With neither: the spawning sub-agent's level or a
  turn-only level, then `CLAUDE_CODE_SUBAGENT_EFFORT`, then — "a subagent on the main
  conversation's model runs at the level you pick in the session ... **On another model, that
  level doesn't apply.** To choose its level, set the `effort` field."
- A level the model lacks "falls back to the highest supported level at or below the one you
  set". `maxEffortLevel` in settings clamps anything above it, `--effort` included.
- Defaults differ by model: Opus 5.5, Sonnet 5.5 and Haiku 5.5 default to `medium` in Claude Code
  (the API page says Sonnet 5.5's API default is `high`); most others `high`; Opus 4.7 `xhigh`.

**What effort does** (platform docs, `build-with-claude/effort`): it "affects all tokens in the
response", including tool calls, and "Lower effort also means fewer and terser tool calls". On
Opus 5, "changing effort does not reliably shorten responses"; on Fable 5.2 "Effort barely
changes how long the model's replies are". That still supports D6's labelling rule: it is
reasoning depth and thoroughness, not the size of the deliverable.

**How an applied level can be seen without asking for it.** `BaseHookInput.effort` (`types.py`):
`HookEffort` with `level`, "Effort level for the current turn ... after any downgrade for the
selected model", "Present for hooks that fire within a tool-use context (PreToolUse, PostToolUse,
Stop, SubagentStop, etc.) on models that support effort." `AgentSession` already registers
`_pre_tool_use` and `_post_tool_use` for every call, and their inputs carry `agent_id`. So the level
each agent actually runs at arrives in-process, per node, on every tool call — this is the
measurement 2026-08-21 §3 asked for, available without a canary.

### A correction to 2026-08-21 §3's evidence

§3 cites run `84cb7f`, where `AgentDefinition.initialPrompt` "reported NONE", as reason to doubt
that a definition field arrives. The SDK docs' `AgentDefinition` table says of `initialPrompt`:
"Ignored when the agent is invoked as a subagent." That NONE was the documented behaviour, not a
dropped field, and is no evidence either way about `effort`. §3's rule — measure before relying —
still stands; the measurement is cheaper than it thought (above).

## 2. What the tree does today (read)

- `driver.AgentSession._options` builds `ClaudeAgentOptions` with `model=self.model` and no
  `effort`, so `--effort` is never in argv; `thinking={"type": "adaptive", "display":
  "summarized"}`. `env=dict(GIT_STATUS_OFF)` — the Python SDK merges `env` over the inherited
  environment, so a `CLAUDE_CODE_EFFORT_LEVEL` in the shell pptmstr was started from reaches the
  CLI.
- `driver.AgentSession._team` sets `description`, `prompt`, `tools` and `model=role.model or
  "inherit"`. `_model_for_type` answers which model a sub-agent of a type runs on, for records.
- `templates.Role` has `model: str | None` and no effort. No built-in role sets `model`:
  `FEATURE` (builder; reviewer, `READ_ONLY_TOOLS`) and `RESEARCH` (investigator, skeptic, both
  read-only). `SOLO` has no roles.
- `model.LaunchSpec` carries `model`; `from_record` carries `record.model` into relaunch and fork.
  `AgentSpawned` and `AgentRecord` carry `model`.
- `sessionfile.SessionFile.model` and `_FIELDS["model"]` store it; `fleetsync.started` writes
  `"model": spec.model` for a run that reached the CLI. `launcher.Recorded` reads model, template
  and cap back, and `LauncherState.pick_session` fills the combos from it.
- Two dialogs choose a model: New Task (`launcher.py`, the `imgui.combo("model", ...)` in the
  draw, `LauncherState.model`, `Draft.model`) and the resume form (`ui/resume_form.py`,
  `ResumeForm.model`, its own combo). `app.py`'s argparse has `--model` for `--task`.
- `model_catalog.probe_catalog` keeps only `model.id` from `/v1/models`. The 2026-09-25 record
  found each model's capabilities carry `effort.{low..max}` and recorded them as "what a future
  effort or thinking control would gate on"; they are dropped today.
- The brief says the session fallback model is `claude-sonnet-5`; the tree's `DEFAULT_MODEL` is
  `claude-sonnet-5-5`. The brief is stale on that point.

## 3. Requirements (team's proposal, not agreed)

- **R1 — the session's effort is a launch field, and its default sends nothing.** `LaunchSpec`,
  `AgentSession` and `ClaudeAgentOptions` gain `effort: EffortLevel | None`, None by default.
  None leaves `--effort` out of argv, exactly as today. *Why not a level as default:* the models'
  own defaults differ (Opus 5.5 `medium`, Opus 5 `high`, Opus 4.7 `xhigh`), so any fixed level
  silently raises or lowers the cost of every launch on some model, and it would override the
  operator's own `effortLevel`/`modelSettings` in Claude Code settings, which "default" respects.
- **R2 — New Task offers it beside the model.** A combo on the model row: `default`, `low`,
  `medium`, `high`, `xhigh`, `max`. Labelled `reasoning effort` (D6: the plain word invites
  "how much work", which is wrong in the expensive direction), with a tooltip that says the
  default is the model's own or the operator's Claude Code setting, and that a level the model
  lacks runs as the nearest one below. Every level is offered for every model: the CLI's
  downgrade makes an unsupported pick safe, and gating needs the capabilities the catalog drops
  (O2). `Draft` carries it so a failed launch puts it back.
- **R3 — stored with the session, sent on every launch of it.** `sessionfile` gains an
  `"effort"` key (text or null, default null; additive, no `FORMAT` change), written by
  `fleetsync.started` beside `"model"`. `launcher.Recorded` reads it and `pick_session` fills the
  combo where the file states one, as it does model. The resume form gets the same combo, filled
  from the file. `AgentSpawned`/`AgentRecord` carry it so `from_record` takes it into relaunch and
  fork — carried like `model` and not dropped like `policy`: it is cost, not permission, and the
  argument `LaunchSpec` gives for dropping `containment` and `policy` does not reach it. *Why it is
  sent again on resume:* `--effort` is per process, and nothing read says a resumed CLI restores
  the level of the session it continues; sending the stored value makes the question moot. A
  resume at a level different from the last run is allowed, and the resume form says the first
  turn may miss the prompt cache (the effort page: changing top-level effort "can invalidate all or
  part of the prompt cache").
- **R4 — `Role.effort`, passed like `Role.model` but without an "inherit".** `Role` gains
  `effort: EffortLevel | None = None`; `_team` passes `effort=role.effort`, and None stays off the
  wire. There is no `"inherit"` for effort, and none is needed for a role on the session's model:
  omission already means the session's level. A role that names its own model and no effort runs
  at *that model's* default, not at the launcher's choice ("On another model, that level doesn't
  apply") — the same silent-lead-only defect `_team`'s `"inherit"` comment guards against for
  model. So: **a role that names a model names an effort**, held by a test over `BUILT_IN` and by
  `Role.__post_init__` refusing the pair half set. The int form is not admitted. *As built (eff-3,
  tpl-T5):* `model = "inherit"` is exempt, since it names the session's model and the session's
  effort applies to it; a user template naming any other model without an effort is refused with
  that reason.
- **R5 — the applied level is shown, not assumed.** `_pre_tool_use` (and `_post_tool_use`) read
  `hook_input.get("effort", {}).get("level")` and, when it differs from what the node last
  reported, emit an intent that sets `AgentRecord.effort_applied`. The detail pane shows `effort:
  high` from that, and `asked: xhigh` beside it when the launch asked for something else. This is
  what turns "the field is set" into "the agent ran at it" (STYLE.md, "'Plumbed through' and
  'works end to end' are different claims"), and it is the only place a `CLAUDE_CODE_EFFORT_LEVEL`, a `maxEffortLevel` clamp or
  a model downgrade becomes visible.
- **R6 — an environment override is said, not undone.** When `CLAUDE_CODE_EFFORT_LEVEL` is set in
  pptmstr's environment, New Task and the resume form show "effort fixed by
  `CLAUDE_CODE_EFFORT_LEVEL=<value>`" under the combo. pptmstr does not strip it: it is the
  operator's own setting. It must never be used as pptmstr's mechanism either — it beats every
  role's `effort`, so setting it per session would erase R4.
- **R7 — a template shows what its roles run on.** Once roles name models (R8), choosing the
  session's model no longer moves the whole team. New Task shows one line under the team combo per
  role: `builder — claude-sonnet-5-5, high`, or `session model, session effort` for a role that
  names neither, so the change is on screen at the moment it matters.
- **R8 — built-in role pairs (proposal; see §4).**
- **R9 — `--effort` on pptmstr's own command line,** beside `--model`, for `--task` launches.
  Choices are the five levels; absent is R1's None.

### What effort does not cover

The lead's Agent tool call may pass its own `effort`, which overrides the role's (§1). The tool's
description tells the model to set it only when asked, and pptmstr's tool blocks already show the
key. A role's effort is therefore a default, not a ceiling. A ceiling is `maxEffortLevel`, which
is the operator's Claude Code setting and out of scope here.

## 4. Built-in role pairs (R8; proposals, marked as such)

Drawn from the brief's §5 ([I] there, untested) and the per-model guidance on the effort page.
None is measured; R5 is what would let a later round measure them.

| Template | Role | Proposed model | Proposed effort | Reason |
|---|---|---|---|---|
| any | lead (the session) | New Task's choice | New Task's choice | Not a role; R1/R2. |
| `feature` | builder | `sonnet` | `high` | Brief: bounded, claimed tasks at half Opus's price. The effort page suggests `medium` for well-specified agentic coding; `high` because this tree states correctness over speed and a board task is not always well specified. |
| `feature` | reviewer | `opus` | `high` | Brief: "a cheap reviewer produces confident misses". |
| `research` | investigator | `sonnet` | `high` | Builds a case, which is judgement. The brief's Haiku row is for bulk reading over many files — a reader in its proposed `deep-research` team, not this role. |
| `research` | skeptic | `opus` | `high` | Brief: "Opus 5.5, `high`" for the skeptic. |

**Ruled (`dq-6713d5ea1386`, 2026-11-20):** asked whether built-in roles name their model by alias
or by full id, the operator answered "By alias using the latest." The table's aliases stand.
eff-4 is boarded once eff-0's measurement (operator command `cmd-20261120T212726Z-625474a53252`)
shows a set effort arriving (O1).

**O1 measured (run, `cmd-20261120T212726Z-625474a53252`, 2026-11-20):** `claude_agent_sdk` 0.2.167,
bundled CLI 2.1.300, session on `claude-sonnet-5`, role "prober" on `claude-opus-5-5`, n=2 per arm,
`CLAUDE_CODE_EFFORT_LEVEL`, `CLAUDE_CODE_SUBAGENT_EFFORT` and the operator's effort settings all
absent. Every arm matched:
- neither set: lead `high`, prober `medium` (each model's default);
- session `low`, role `high`: lead `low`, prober `high`;
- the same with `CLAUDE_CODE_EFFORT_LEVEL=medium` in env: lead `medium`, prober `medium` (the
  variable overrides both).
The spawn call carried no effort or model of its own in any run. The command's exit status 1 came
from `tee` (its `$TMPDIR` was unset outside the sandbox), not from a mismatch. So a set effort
arrives, for the session and per role.

**Aliases, not ids, and this departs from 2026-09-25 knowingly.** That record refused aliases in
the launcher because the probe returns ids and an alias list is a second list nothing refreshes. A
role's model is the opposite case: a constant in source that no probe touches, which is exactly the
"verified at build time" list 2026-09-25 removed. `AgentDefinition.model` accepts `opus`,
`sonnet`, `haiku` (docs, the `AgentDefinition` table) and the CLI keeps them current. The cost: an
alias moving to a new model moves what `high` means (Sonnet 5.5's "levels are calibrated
differently" from Sonnet 5), and `_model_for_type` reports `sonnet` rather than an id for such a
worker — R5's hook does not carry the model, so the card would say the alias until O3 is settled.

The pricing consequence goes both ways and is the point of the change: on an Opus session the
builders get cheaper; on a Sonnet session (today's `DEFAULT_MODEL`) the reviewer and skeptic get
dearer. R7 is what keeps that from being silent.

**Reverted for the built-ins (operator, 2026-11-23):** "I'd like 'research' and 'feature' rolled
back to their originals that use the same model for each role. Then introduce new templates that
test the multi-model layout." `feature` and `research` name no model and no effort on any role
again (tpl-revert), so every role runs on the model and effort picked for the session in New Task,
and `launcher.role_lines` says `session model, session effort` for each. The table above stands as
the reasoning for the layouts, not as what the built-ins run. `Role.model`, `Role.effort` and R4's
rule are unchanged: templates from files use them, and the multi-model layouts are tested as
template files under `examples/templates/` (tpl-multi), which the operator copies into
`~/.config/pptmstr/templates/`. The pricing consequence above no longer applies to a built-in team.

## Open (each with what is done if nobody answers)

- **O1 — whether a set effort arrives.** Unmeasured. *If unanswered:* the probe task (eff-0) is
  built first and the role pairs (eff-4) wait on it; R1–R4 are built regardless because they only
  send what the SDK documents.
- **O2 — gating the combo on the model's supported levels.** Needs `probe_catalog` to keep
  `capabilities.effort` rather than `model.id` alone. *If unanswered:* all five are offered, and
  the CLI's downgrade plus R5's applied level cover a pick the model lacks.
- **O3 — what a role on another model with no effort runs at.** The docs say only that the
  session's level "doesn't apply". R4's rule makes it not arise for built-ins; an operator-written
  template (F3) can still produce it. *If unanswered:* R4's `__post_init__` refusal covers every
  `Role`, built-in or not.
- **O4 — whether the operator wants the team to follow the session's model** (one switch that
  sends `"inherit"` for every role, today's behaviour) rather than R8's fixed pairs. *If
  unanswered:* not built; R7's line is the surface, and the switch is a later task if asked for.
- **O5 — `thinking` stays coupled.** D6: effort is meaningful because `thinking` is adaptive. On
  Opus 5.5 thinking cannot be turned off at all (a 400), so a future thinking control must refuse
  `disabled` per model, not only keep effort working. *If unanswered:* no thinking control is
  built, as today.

## Not doing

- Mid-session effort changes. No SDK mechanism (`set_effort` absent; `apply_flag_settings` and
  `get_settings` unwrapped by the Python SDK). Revisit if the SDK wraps them.
- The integer form of `AgentDefinition.effort`. Internal, and `ClaudeAgentOptions.effort` cannot
  take it, so a role and a session would speak different units.
- Setting `CLAUDE_CODE_EFFORT_LEVEL` or `CLAUDE_CODE_SUBAGENT_EFFORT` through `env` (R6).
- Persisting a default effort in `Settings`. Like `policy`, it is chosen per launch; a remembered
  level is set for the session being watched and forgotten for the others.
- Costing teams by price table (the brief's question 3). Separate.

## Build plan

Ordered; each is one task. [`2026-11-20-a-session-can-start-linked.md`](2026-11-20-a-session-can-start-linked.md)'s
nl-1 also edits `launcher.py`, `model.py` and `app.py` and orders itself after eff-2.

1. **eff-0 — measure whether effort arrives.** *Writes* `scripts/verify_effort_arrives.py`. A team
   session launched with `effort="low"` and one role with `effort="high"` on a different model,
   each made to call one harmless tool; record `hook_input["effort"]` and `agent_id` from
   `PreToolUse`. Three arms: neither set (expect the models' defaults), both set, and both set
   with `CLAUDE_CODE_EFFORT_LEVEL=medium` in `env` (expect `medium` everywhere). *Must not break:*
   "Nothing under `pptmstr/` changes; the script states each arm's expected and observed level."
2. **eff-1 — session effort, plumbed.** *Writes* `pptmstr/model.py` (`LaunchSpec.effort`,
   `AgentSpawned.effort`, `AgentRecord.effort`, `from_record`), `pptmstr/driver.py`
   (`AgentSession(effort=)`, `_options`, `announce`), `pptmstr/app.py` (`AgentSession` construction;
   `--effort` argparse, R9), `pptmstr/sessionfile.py` (`_FIELDS["effort"]`),
   `pptmstr/fleetsync.py` (`started`), and `tests/test_driver.py`, `tests/test_sessionfile.py`,
   `tests/test_fleetsync.py`. *Must not break:* "A launch whose effort is None builds the same
   argv as today, with no `--effort`."
3. **eff-2 — the controls.** *Depends on* eff-1. *Writes* `pptmstr/ui/launcher.py` (combo on the
   model row, `LauncherState.effort`, `Draft.effort`, `Recorded.effort`, `pick_session`, R6's
   notice), `pptmstr/ui/resume_form.py` (combo, filled from the file; the cache note), and
   `tests/test_launcher.py`, `tests/test_resume_form.py`. *Must not break:* "Picking a session
   whose file names no effort leaves the combo as it was, as `pick_session` does for model."
4. **eff-3 — `Role.effort`.** *Writes* `pptmstr/templates.py` (`Role.effort`, `__post_init__`
   refusing a model without an effort), `pptmstr/driver.py` (`_team`; an `_effort_for_type`
   beside `_model_for_type` for records), `tests/test_templates.py`, `tests/test_driver.py`.
   *Depends on* eff-1 (both write `driver.py`). *Must not break:* "A role with no effort gives an
   `AgentDefinition` equal to today's."
5. **eff-4 — built-in pairs and the team line.** *Depends on* eff-0 (a measured arrival) and
   eff-3, eff-2. *Writes* `pptmstr/templates.py` (§4's table), `pptmstr/ui/launcher.py` (R7),
   `tests/test_templates.py`, `tests/test_launcher.py`. *Must not break:* "`SOLO` is unchanged,
   and every built-in role that names a model names an effort."
6. **eff-5 — the applied level.** *Depends on* eff-1. *Writes* `pptmstr/driver.py`
   (`_pre_tool_use`/`_post_tool_use` read `effort.level`), `pptmstr/intents.py` and the reducer under
   `pptmstr/store/` for the new intent, `pptmstr/model.py` (`AgentRecord.effort_applied`),
   `pptmstr/ui/detail.py`, tests beside each. Read STYLE.md before adding the intent. *Must not
   break:* "A hook input without `effort` changes nothing; the gate's decision is unaffected by
   it."
