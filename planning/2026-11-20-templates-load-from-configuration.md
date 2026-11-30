# Templates load from configuration, and stay a shape

**Dated:** 2026-11-20 · **Status:** design, not built. Nothing boarded beyond this record's own
task. Requirements below are the builder's and not agreed until the operator reads them. ·
**Found by:** inventory item F3 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md),
question 1 of `~/Documents/2026-11-02-a-team-is-priced-by-its-roles.md`, and
[`2026-09-03-a-dangerously-autonomous-mode.md`](2026-09-03-a-dangerously-autonomous-mode.md) §6.7. ·
**Evidence:** the working tree of `feat-coordinator-and-bug-fixes` on 2026-11-20, mid-round (other
builders writing). Everything about pptmstr's code below is **read**. The SDK facts are **run**:
`AgentDefinition`'s source, `EffortLevel` and `PermissionMode` were printed from the installed
`claude_agent_sdk` 0.2.167 in `.venv`. Nothing was built or tested. Effort per role is designed in
[`2026-11-20-effort-is-chosen-per-session-and-role.md`](2026-11-20-effort-is-chosen-per-session-and-role.md)
(task `des-effort`, being written beside this one); this record only says where a template carries it.

## What was asked, verbatim

The research brief, question 1: "**Where new teams live.** Added to `BUILT_IN`, or loaded from
user-defined templates (for example under `~/.config/pptmstr/`). The second matches the
"operator-editable configuration" comment, but
`planning/2026-09-03-a-dangerously-autonomous-mode.md` §6.7 ties template names to the launch path,
so a loader must keep a template a shape and never a permission."

The constraint, 2026-09-03 §6.7: "**Selecting the mode by template is out.** ... a policy keyed on
it, with `shape` silently fallen back to `SOLO`, is autonomy-on with containment-off, logged as
"launched as solo". And `templates.py` is committed to being operator-editable configuration, which
is the wrong place for a permission."

The operator's scope for this round (relayed from the retrospective record): "We should not be
narrowing scope."

## What the tree has today (read)

- **Templates are code.** `templates.BUILT_IN = (SOLO, FEATURE, RESEARCH)`; `by_name` and `names`
  read only that tuple. The comment above `RESEARCH` calls the file "operator-editable
  configuration", and there is no loader.
- **A role is five fields.** `Role(name, description, prompt, tools, model)`. `tools=None` means
  inherit the session's surface; a tuple restricts, and `Role.tool_list` appends `BUS_TOOL_NAMES`
  (and `COMMAND_TOOL_NAMES` when contained) itself.
- **`AgentSession._team` is the only place a role becomes an `AgentDefinition`**, and it sets four
  fields by name: `description`, `prompt`, `tools`, `model` (`role.model or "inherit"`).
- **The gate never reads a role or a template.** `_gate_tool_use` calls
  `classify(tool_name, tool_input, self._policy_for(agent_id), ...)`; `_policy_for` answers from the
  session's policy and the rung's `inherits_to_subagents`. Nothing on that path names a template.
  This is the property the whole design leans on, and it is already true.
- **Policy text in a worker's prompt is code-built.** `worker_prompt` puts `role.prompt` first and
  then `_unattended_lines(policy, contained)` and the bus lines; `lead_briefing` does the same around
  `template.lead_prompt`. A template's prose comes first and the gate's account of itself follows it.
- **The name is the only thing recorded.** A root record carries `template` as a string;
  `addresses._addresses` re-resolves it with `by_name` to get the declared role names that
  `address_for` steps over; `app._launch` resolves `LaunchSpec.template` and falls back to `SOLO` on
  an unknown name, with a log line.
- **The launcher and resume form hold an index**, not a name: `LauncherState.template_index`,
  `ResumeForm.template_index`, each into `templates.names()`; `pick_session` maps a recorded name
  back with `names.index(...)`. The draft lives in memory only.
- **A recorded name this build lacks resumes as solo without saying so.** `resume_form` treats a
  *missing* name as `UnknownTeam` and offers the combo, but a *present* name is shown as a fact
  (`_fact("team", form.template ...)`) and then reaches `_launch`'s solo fallback. Today that needs a
  renamed built-in; with user templates it needs only a deleted file.
- **`--template` is an argparse `choices=templates.names()`**, evaluated when the parser is built.
- **The configuration directory is `settings.config_dir()`** (`$XDG_CONFIG_HOME/pptmstr`, else
  `~/.config/pptmstr`). Its precedent for a bad file is `settings.load`: "A corrupt or hand-edited
  config must not stop the app from starting".

### What the SDK would let a template reach (run)

`AgentDefinition` in 0.2.167 has, beside the four fields `_team` sets: `disallowedTools`, `skills`,
`memory`, `mcpServers`, `initialPrompt`, `maxTurns`, `background`, `effort` and **`permissionMode`**
(`Literal['default', 'acceptEdits', 'plan', 'bypassPermissions', 'dontAsk', 'auto']`). `effort` is
`Literal['low', 'medium', 'high', 'xhigh', 'max'] | int`.

So a loader that passed a file's role table through to `AgentDefinition(**role)` would let a text
file set `permissionMode="bypassPermissions"` on a worker, or attach an MCP server the session was
never launched with. Whether the gate's `PreToolUse` hook would still see that worker's calls under
`bypassPermissions` was **not checked**, and this design does not need it checked: the field is
never forwarded. That is the concrete form "a shape and never a permission" takes here.

## Requirements (builder, not yet agreed)

- **R1 — one file per template, under `config_dir()/templates/`, in TOML.** `<name>.toml`, read
  with the standard library's `tomllib` (Python ≥ 3.11 is the floor in `pyproject.toml`). TOML over
  the JSON `settings.json` uses because a template is mostly multi-paragraph prompt prose, which
  JSON forces onto one escaped line and TOML's `"""` strings do not; and pptmstr never writes a
  template, so a read-only parser is enough. The **file stem is the name**, and there is no `name`
  key: one source of truth, so two files cannot claim one name.

- **R2 — the schema is a closed allowlist, and an unknown key refuses the template.** Top level:
  `description` (required), `lead_prompt` (required, may be empty), `spawn_order` (optional list),
  and `[[role]]` tables. A role: `name`, `description`, `prompt` (required), `tools` (optional list),
  `model` (optional), `effort` (optional, once `des-effort` adds `Role.effort`). **Any other key at
  either level refuses the whole file, naming the key.** Not ignored: a file that says
  `permission_mode = "bypassPermissions"` or `policy = "autonomous"` is written by an operator who
  believes they set something, and the one honest answer is that the file did not load and why.
  Ignoring it would ship a team that differs from its description with nothing on screen.

- **R3 — the loader produces `WorkTemplate` and `Role` values and nothing else.** No dict reaches
  the driver. `_team` keeps naming every `AgentDefinition` field it sets, so `permissionMode`,
  `mcpServers`, `skills`, `memory`, `disallowedTools`, `initialPrompt`, `maxTurns` and `background`
  stay unset for every role whatever its source. Adding a field to `Role` is a code change reviewed
  against this record, not a schema edit.

- **R4 — what a template may never grant, stated as what the code guarantees.**
  1. *No policy.* No key selects, raises or names a `Policy`, and none can be added under R2. The
     gate keeps reading `_policy_for(agent_id)` and nothing else; §6.7 stands.
  2. *No tool beyond the session's surface.* `tools` restricts and cannot add: it becomes
     `AgentDefinition.tools`, an allowlist over what the CLI was launched with, and every call that
     results is still classified under the session's policy. An unknown name reaches nothing (the
     classifier's unknown-tool fallthrough is `REQUIRE_APPROVAL`, 2026-09-03 §6.1). Whether the SDK
     rejects a name the CLI does not offer, or silently drops it, was not checked.
  3. *No bus surface.* A `tools` entry starting `mcp__pptmstr__` refuses the file. The bus tools are
     added by `tool_list` (`templates.BUS_TOOL_NAMES`'s comment: forgetting them makes a worker
     unreachable), the command tools only when contained, and the peer tools are a lead's and refused
     to a worker by their handler. A template naming any of them is either redundant or describes a
     worker that will be refused.
  4. *No `Skill` in a restricted list.* Refused with the reason `_team`'s docstring gives: it would
     hand a restricted role a way to load a user's or project's skill whose `` !`command` `` lines run
     on one approval. A role that should load skills inherits (`tools` absent), as `builder` does.
  5. *No prose that settles a permission.* A template's prompts are free text and can say anything,
     including "you may run anything without asking". They cannot change the gate, and the
     code-built policy lines follow them in every prompt. Detecting such prose is not attempted (it
     is the prose-guard the tree has already declined); the prompts' position is the guarantee.

- **R5 — a template may not take a built-in's name.** `solo.toml`, `feature.toml` or
  `research.toml` refuses, naming the built-in. Shadowing would change what every recorded session
  under that name restores as (`addresses._addresses` re-resolves the name), and would make
  `solo` -- the fallback `_launch` uses -- something an edit can turn into a team.

- **R6 — names and roles are validated as addresses.** The stem matches `[a-z][a-z0-9-]*`. Role names
  are lowercase (they are bus addresses and `resolve_role` lowercases), unique within the template,
  not one of `naming.ROOT_NAMES` (`lead`, `main`, `root`), and not ending in `-<digits>` (that suffix
  is the instance convention: a role named `builder-2` collides with the second `builder`).
  `spawn_order` entries must name roles of the template. `model` is checked for shape only (an alias
  from the SDK's comment -- `sonnet`, `opus`, `haiku`, `inherit` -- or a `claude-` id), not against
  the live catalog, because `model_catalog` probes the network and loading must not.

- **R7 — a broken template does not stop the app, and is shown where templates are chosen.** Each
  file loads or refuses on its own; one bad file costs that template only. A refusal is a value
  (`TemplateRefused(path, reason)`), logged once at load, and the New Task dialog shows a notice under
  the team combo while any exist: "2 templates were not loaded: deep-research.toml: unknown key
  'permission_mode'; ...". A refused template is not in the combo. `--template <name>` naming a
  refused file exits with that file's reason rather than argparse's "invalid choice".

- **R8 — loaded once, at startup, before the parser is built.** `templates.names()`/`by_name` read a
  module-level registry set by one `load_user_templates()` call in `app.main` ahead of argparse.
  Indices into `names()` are then stable for the run, which is what the launcher's and resume form's
  `template_index` already assume. Editing a file takes effect on the next start; the notice in R7
  says where the files are read from.

- **R9 — listed built-ins first, then user templates by name.** The combo shows `solo`, `feature`,
  `research`, then the user's in stem order. A user template's description is shown with the same
  notice the built-ins get, followed by its file path, so the operator can tell which one they are
  about to launch and where to edit it.

- **R10 — a recorded team this run does not have is asked about, not run as solo.** When the resume
  form's recorded name is not in `names()`, it is treated as `UnknownTeam` with the reason "this
  session ran as '<name>', which this run does not have" and the combo offered. `_launch`'s silent
  solo fallback stays for the command line only, where it already logs.

## The lead-level roles: coordinator and hands lead

Templates describe roles **inside one team**: the workers a lead spawns through `Agent`, plus that
lead's own briefing prose. A coordinator ([`2026-10-21`](2026-10-21-a-coordinator-session-holds-a-mandate.md),
F6) and a hands lead (F4) are not workers -- each is a session, and what distinguishes each is
what it may do: hold a mandate over linked leads, or make external writes under a posting policy.
Both are permission-shaped, so by R4 and §6.7 neither is something a template can confer. **A
template does not describe them.** A coordinator or hands session may still be *launched with* a
template for its own workers, and its `lead_prompt` may describe the work in prose; the mandate or
the posting policy comes from wherever F4 and F6 decide, never from the template's file or name.

## Open

- **O1 — reload without restart.** R8 trades an edit-and-retry loop for index stability. A
  "reload templates" action that remaps both `template_index` fields by name is small, and is left
  until restart proves annoying.
- **O2 — editing a template changes how old sessions restore their addresses.** The root record
  carries the template's *name*; `addresses._addresses` re-derives the declared role set
  from the template as it is *now*. A user template edited between a run and its restore can step
  `address_for` over different names than the run did. The cause-level fix is recording the
  declared role names on the root record at launch (the address-on-the-record direction
  `_addresses`' docstring already names); it touches the record format and is not proposed
  here. Built-ins have the same exposure on a code change and nobody has hit it.
- **O3 — model checked against the catalog.** R6 checks shape only. A launch-time warning when a
  role's model is not in the probed catalog would catch a typo before a worker fails to spawn.
- **O4 — one template, several files.** A shared prompt fragment (the reviewer stance, say) reused
  across templates would need includes; nothing asks for it yet.

## Not doing

- **No policy, containment, cap or connector field in a template, ever** (R2, R4, §6.7).
- **No writing of template files by pptmstr** (no in-app editor). A file the operator owns is edited
  by the operator.
- **No migration of the built-ins to files.** They stay code: `solo` is the launch fallback and must
  not be something a deleted file changes, and the others are the reference shapes tests hold.

## Build plan

Each is one task; T1 first, T2–T4 depend on it, T5 needs `des-effort`'s `Role.effort` build.

| Task | Files | Must not break |
|---|---|---|
| **T1 — loader and registry.** `templates/` TOML loader producing `WorkTemplate`/`Role` or `TemplateRefused`; R1, R2, R3, R4.3–4.4, R5, R6; module registry with `by_name`/`names` reading built-ins then loaded. Tests: every refusal reason; an unknown key (`permission_mode`, `policy`) refuses; a built-in name refuses; `mcp__pptmstr__*` and `Skill` in `tools` refuse; `-2` role suffix and `lead` refuse; a valid file round-trips to the expected `WorkTemplate`. | `pptmstr/templates.py` (or a new `pptmstr/template_files.py` that imports `templates`), `tests/test_template_files.py` | "No key in a template file reaches a `Policy`, and `by_name('solo')` is the built-in whatever is on disk." |
| **T2 — `_team` holds its field list.** A test that builds `_team()` for a loaded template with every role field set and asserts every `AgentDefinition` field outside description/prompt/tools/model/effort is `None`, and a test that `_gate_tool_use`'s classification for a sub-agent is unchanged by its role's source. | `pptmstr/driver.py` (test-only unless a gap is found), `tests/test_driver*.py` | "A worker's permissions are its session's policy and nothing in its role." |
| **T3 — load at startup, CLI.** `load_user_templates()` in `app.main` before argparse; `--template` naming a refused file exits with its reason; log one line per refusal. | `pptmstr/app.py`, `tests/test_app*.py` | "A malformed template file does not stop the app from starting." |
| **T4 — launcher and resume.** Combo order and per-template notice with path (R9); refusal notice under the combo (R7); recorded-but-absent name becomes `UnknownTeam` with a reason (R10). | `pptmstr/ui/launcher.py`, `pptmstr/ui/resume_form.py`, `pptmstr/app.py` (`_open_resume`'s template line), their tests | "A resume never runs as a different team than the form showed." |
| **T5 — `effort` in the schema.** Accept `effort` per the values `EffortLevel` lists, once `Role.effort` exists. | the T1 files | "An effort value the SDK does not list refuses the file rather than reaching the SDK." |
