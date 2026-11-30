# Multi-model team templates, for testing

The built-in `feature` and `research` teams run every role on the model and effort
picked for the session (the operator's ruling of 2026-11-23,
`planning/2026-11-20-effort-is-chosen-per-session-and-role.md`, after §4). These
files are the multi-model layouts, kept as templates so they can be tried against
the built-ins without changing them. pptmstr does not load this folder; shipping
templates with the app is for a later date.

The layouts come from `~/Documents/2026-11-02-a-team-is-priced-by-its-roles.md` §5,
where every one of them is inference and none is measured.

## Installing

Copy the files you want into `~/.config/pptmstr/templates/` and restart pptmstr:
templates are read once, at startup. Each file's name without `.toml` is the name in
New Task's team combo. A file that does not load is listed under the combo with the
reason, and the others still load.

```sh
mkdir -p ~/.config/pptmstr/templates
cp examples/templates/*.toml ~/.config/pptmstr/templates/
```

A template cannot set the lead's model: the lead is the session, and its model and
effort are New Task's. Each file's description, shown under the combo, names the
session model to pick, and New Task shows each role's model and effort beneath it.

## What each file varies

| File | Against | Roles (model / effort) | Session to pick |
|---|---|---|---|
| `feature-split.toml` | `feature` | builder sonnet/high, reviewer opus/high | Opus at high |
| `feature-lean.toml` | `feature` | builder sonnet/medium, reviewer sonnet/high | Opus at high |
| `feature-heavy-review.toml` | `feature` | builder sonnet/high, reviewer opus/xhigh | Opus at high |
| `research-split.toml` | `research` | investigator sonnet/high, skeptic opus/high | Opus at high |
| `research-wide.toml` | `research` | investigator haiku/medium, skeptic opus/high | Opus at high |
| `deep-research.toml` | `research` (a larger shape) | reader haiku/medium, analyst sonnet/high, skeptic opus/high, writer opus/high, citation-checker sonnet/medium | Fable 5.1; Opus at xhigh for narrower runs |

- `feature-split` and `research-split` are the pairs eff-4 gave the built-ins before
  the revert.
- `feature-lean` tests the brief's "a cheap reviewer produces confident misses": run
  it and `feature-split` on the same task and compare what the reviewers find.
- `feature-heavy-review` differs from `feature-split` in the reviewer's effort alone,
  so a difference between them is effort's, not the model's.
- `research-wide` puts the bulk reading on Haiku. Keep each line of enquiry small
  enough that the investigator's prompt stays under 100K tokens; above that Haiku's
  rate is five times higher.
- `deep-research` is the brief's proposed team: the lead plans and runs rounds of
  readers over the board, and the writer is the one role with `Write` and `Edit`,
  for the report file.

The `feature-*` and `research-*` files use the built-ins' lead prompt and role
prompts word for word (`tests/test_example_templates.py` holds them to it), so a
difference in a run is the models' and efforts' and not the prompts'.

## What the comparison can measure

**Dollars are per session only.** A session reports its total cost once; a worker
reports tokens, not dollars
(`planning/2026-10-17-a-sub-agents-spend-is-tokens-not-dollars.md`). Comparing two
shapes by cost is whole-session dollars across whole runs, or tokens multiplied by a
price table outside pptmstr; which of the two is the brief's question 3, and it is
not resolved.

An alias (`sonnet`, `opus`, `haiku`) is resolved by the CLI to its latest model when
the worker starts, so what a file runs moves when an alias does. Whether a level is
supported on a model is not checked at load; the CLI downgrades one a model lacks,
and DETAIL shows the level a worker's calls reported running at.
