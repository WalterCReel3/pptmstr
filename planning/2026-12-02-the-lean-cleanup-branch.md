# The lean-cleanup branch: what was cut, what it measured, what was left

**Dated:** 2026-12-02 · **Status:** built. The cuts below are committed on
`chore/lean-cleanup` (base `6d89070`). The branch-wide test, lint and type run is the
board's `t9-gate` and is **not** in this record; see section 7. · **Board task:**
`t8-record` · **Source:** the lean audit, `research/LEAN-AUDIT.md` (commit `287d21d`,
outside this repository), Table A, Table B, §4, §6, §7, §8.

**Basis key.** **run** means a command was executed here and its output read.
**relayed** means taken from the result of the board task that did the work, and not
re-checked here. **read** means code or records read and nothing run. Where a figure
carries no tag, it is a **run** figure from `git log 6d89070..HEAD --numstat` or
`git diff --numstat 6d89070 HEAD`, taken before this record was added.

The operator's concern was that a lot of code had been added in the last PR and the
project was gathering fluff. The audit's answer was a ranked list. This branch took
the part of it that changes no behaviour and kept to its rules: re-verify each row
against the tree before cutting; skip any row whose evidence does not hold; touch
nothing in Table C or §6.

---

## 1. Totals

`git diff --numstat 6d89070 HEAD` (run): 57 files changed, **606 insertions, 13,431
deletions**, net **-12,825**. By directory, insertions/deletions (run):

| Directory | Added | Removed |
|---|---:|---:|
| `planning/2026-11-06-refactor-graph/` | 9 | 8,303 |
| `tests/` | 123 | 2,104 |
| `pptmstr/` | 19 | 1,475 |
| `scripts/` | 22 | 1,170 |
| `planning/` (rest) | 403 | 363 |
| `notes/` | 25 | 12 |
| `pyproject.toml` | 5 | 4 |

Of the net, about 8,300 lines are data files and 3,500 are an unwired module and its
test; the rest is a probe's unreachable half, a record fold, and rewording. The
production code that runs lost 1,475 lines, of which 1,458 are `requests.py`. Nothing
that runs in the application changed except one function (section 2, `830046e`).

## 2. Commits

Thirteen commits, oldest first, all 2026-12-02 between 08:12 and 08:17 -0500 (run,
`git log --format='%h %ad'`). Added/removed are from `--numstat`.

| Commit | Subject | +/- | Task |
|---|---|---:|---|
| `1a68147` | The planning status table cites files that exist and records the 72 h approval park as built | +5/-5 | quick wins |
| `830046e` | A path that cannot be resolved lies inside the directory it is asked about | +45/-2 | correctness |
| `375671d` | Planning records whose code has landed say so in their status line | +43/-10 | quick wins (carries one correctness file, below) |
| `6248937` | The figure render probe names only what pptmstr still has | +2/-135 | correctness |
| `75f4deb` | The displaylist probe keeps selftest and dump; the window-comparison run mode is cut | +33/-1,034 | A3 |
| `f180e56` | Comments cite the planning record that quotes a measurement, not a log that was never committed | +18/-17 | quick wins |
| `f517d77` | The dev-dependency comment describes the lint step the Makefile runs | +5/-4 | quick wins |
| `11b5508` | The refactor-graph directory keeps the data its records cite and drops the rest | +3/-8,299 | A1 |
| `4ccb699` | The real-config guard reads scripts in subdirectories too | +21/-3 | archive |
| `f78acb1` | The silent-failures record carries where each item came from, and the second record is gone | +161/-346 | A7 |
| `3326a09` | The unwired request-file module is cut; the channel-name rule is pinned against a directory-name oracle in its own test | +38/-3,556 | A2 |
| `a804c52` | A docstring rule is proposed: dated history lives in records, docstrings state what is true now | +211/-0 | DS1 |
| `ddc8f49` | Three spent probes live under scripts/archive/, and every record that cites them follows | +22/-21 | archive |

The commit order is not the task order. One attribution slip: `tests/test_figure_render_probe.py`
(+27) was staged by the correctness task and swept into `375671d` because the index is
shared; it is correct and in HEAD, but it belongs with `6248937` (relayed from the
correctness task's note; confirmed by `--numstat` showing the file in `375671d`).
Because of it, the `375671d` row above is +16/-10 of status lines and +27 of test.

## 3. Lines against the audit's estimates

"Audit" is the figure in the Table A or B row. "Measured" is from `--numstat` (run)
unless tagged. A removal figure is lines deleted; the added lines are given beside it
so the net is visible.

| Row | What | Audit | Measured removed | Added | Net | Why it differs |
|---|---|---:|---:|---:|---:|---|
| PL3 (A1) | uncited refactor-graph data | 9,147 | 8,299 | 3 | -8,296 | `settle.py` is cited by the modules-are-named record at lines 14, 126 and 618 (relayed), so it and the 848-line `communities.json` it reads stay. 8,299 + 848 = 9,147. The 3 added lines reword one sentence in that record, which said the files beside `graph.py` "are its output". |
| PR1 (A2) | `requests.py` and `tests/test_requests.py` | 3,533 | 3,556 | 38 | -3,518 | `requests.py` 1,458 + test 2,074 = 3,532 (the audit counted the test as 2,075). The 38 added lines are the oracle and its docstring in `test_provenance.py`, two docstring rewordings, a dated note on the 2026-10-17 record, and a note on `p05`. |
| SC6 (A3) | `run` and `_historical_run` | 520 (520-735) | 1,028 in the script (1,034 over three files) | 13 in the script (33 over three) | -1,015 in the script (2,597 to 1,582 lines, run) | The native drawing layer was reachable only from the two cut functions (section 4.1), so it went with them. |
| PL5 (A7) | fold the 11-29 and 11-30 records | 350 | 346 over three files | 161 | -185 (984 lines to 799, relayed) | The audit's figure is gross lines; the folded record kept the findings, so the net is smaller. The fold went the other way from the audit's wording (section 4.2). |
| PL4 (A5) | condense the vector-displays record | 1,500 | 0 | 0 | 0 | Skipped (section 5). `75f4deb` touches the record in 5 lines to say `run` was cut; that is not the audit's cut. |
| Moves (Table B) | SC5 and SC13, subset | 0 saved | 0 | 0 | 0 | Three scripts moved (770 + 204 + 261 = 1,235 lines, run `wc -l scripts/archive`), none deleted. The 373-line test did not move (section 5). |
| Correctness | `_lies_inside`, render-probe import | none priced | 137 | 74 | -63 | `_lies_inside`: +5/-2 in `worktree.py`, +40 test. Probe: -135/+2, plus +27 test. |
| Quick wins | status lines, CSV, citations, comment | none priced | see rows | | | `1a68147` +5/-5; `375671d` +16/-10; `f180e56` +18/-17; `f517d77` +5/-4 (run). A wording change in each, no net removal. |
| DS1 | docstring rule | del 1,500-4,000 | 0 | 211 | +211 | Written up only (section 5). The added lines are the proposal record, not a cut. |

Reading the table: two rows delivered more than their figure (A2 slightly, A3 almost
twice); A1 delivered 91% of it; A7 matched its figure gross (346 of 350) but its net
is about half (185); A5 delivered nothing. None of the shortfalls is a mistake in the cut. Each is a place
where the audit's evidence did not hold when read against the tree (section 6).

## 4. What was cut, and what was kept alongside

### 4.1 A3: more than `run` and `_historical_run` went (relayed from `t4-a3`)

The spec said to cut `run` and `_historical_run` and whatever became unreachable only
from them. A name-load scan to a fixpoint found the whole native drawing layer was
reachable only from them: `native_figure_class`, `build_geometry`, `Geometry`,
`_text_width`, `_dedupe`, `LABEL_OVERFLOW`, `inks`, `mix`, `_em_ratio`, `on_node_click`,
`DrawStat`, `_Native`, `summary`, `fence`, the `FILL_*` constants, and three imports.
That is why `scripts/displaylist_proto.py` went from 2,597 lines to 1,582 (run) and not
by the audit's 520-735.

Kept: `selftest`, `dump`, `diagrams()` with its `bundle193_probe` import, `hostile`,
`child_layout`. `__main__` now takes `selftest` and `dump` only; no argument or an
unknown one prints a usage line to stderr and exits 2. It used to default to `run`,
which refused. `selftest` printed "selftest: ok" and `dump` exited 0 before and after
(run by the task; no test exercises either).

### 4.2 A7: the fold went the other way (relayed from `t5-a7-a5`)

The audit and the spec said to fold the 2026-11-29 record into 2026-11-30. About 30
comments and tests cite the 11-29 file by name and by its A1 to A6 sections, and none
cite 11-30. Folding the other way re-points one citation
(`planning/2026-11-30-decisions-reach-the-operator.md`, line 233) and touches no code.
So `2026-11-30-where-the-silent-failures-came-from.md` (321 lines) was deleted and its
findings became the last section of `2026-11-29-a-session-never-fails-silently.md`
("Where each item came from"): the timeline, the check of the coordinator's finding,
an origin entry per item A1 to A6, the operator's named examples, and the
double-announce finding. Every verdict, commit and date was kept. Dropped: the printed
`git` command output, which restated commits already in the tables; the restated
causes; the duplicate header and "Not run" list (merged into the Verification boundary).

The one thing not re-derivable from the result: the commands are gone, and can only be
rebuilt from the symbols. The record's own six citations of never-committed
`scripts/verify_*.last.txt` logs now say "log not committed; what it showed is quoted
here".

### 4.3 A2: the retargeted pins (relayed from `t3-a1-a2`, oracle check run by that task)

`tests/test_provenance.py` now carries `_directory_refuses`, the `address_refusal` rule
inlined, so the property "every channel name is a name a directory can have" still has a
test. That task compared it with the original over `_NAMES` plus `a/b`, `..x`,
255-byte and 256-byte names, the empty name and a lone surrogate, and found 0
disagreements. The `MAX_RECORD_BYTES` pin in `tests/test_journal.py` (10 lines) compared
two modules and has nothing left to compare, so it went. Probe `p05` imported the cut
module and moved to `probes/archive/p05_symlinks.py` with a note that it no longer
runs; `results.txt` still carries the old path as a heading, left as recorded output.
The 2026-10-17 record's Deferred item has a dated note that the module was cut; the item
stays deferred. The commit body says the oracle is "14-line"; it is about 17 with its
docstring. The history is not rewritten, so the body stays.

### 4.4 Correctness (§8), with a test that failed first (relayed from `t1-correctness`)

- `worktree._lies_inside` returned False on `OSError` and `ValueError`, and `detect()`
  reads False as "the main checkout is not inside the worktree" and carries on, so it
  failed open where `tree.lies_inside_checkout` and `app._inside_worktrees` fail
  closed (the task read all three). It now returns True. The diff is that function
  only, +5/-2. Two tests were added to `tests/test_worktree.py`, one direct and one
  through `detect()` expecting `Unclassified`; both failed before the fix and the file
  passed (148) after.
- `scripts/figure_render_probe.py` imported `pptmstr.figures.render.rasterise`, which no
  longer exists. The R3 arm measured rasterising hostile SVG, so it cannot be repaired
  without the raster stack; it was removed (`r3_cases`, `r3_child`, `probe_r3`, the
  `R3_*` constants, the dispatch entry). `DIAGRAMS`, which `displaylist_proto.diagrams()`
  reads by `ast`, is untouched. A new `tests/test_figure_render_probe.py` walks the
  script's AST and asserts every `from pptmstr... import name` resolves; it failed
  before and passes after.

### 4.5 Quick wins (§4, §7) (relayed from `t2-quickwins`)

- **Status lines.** Changed to say what is built: 2026-11-29 (built in `e9502f8`),
  2026-11-30-decisions-reach-the-operator (R1 to R8 built in `e9502f8`; R9 explicitly not
  built per `runmetrics._NO_APPROVALS`; R10 not checked), 2026-11-20-a-lead-reads-what-is-pending
  (built in `807c4e1`), 2026-11-20-what-a-coordinated-run-measures (partly built; met-3,
  met-4 and sb-1 unchecked), 2026-11-06-modules-are-named (the "Nothing is built yet"
  line replaced). Three of the audit's "to check" rows were also confirmed and fixed:
  commands-are-granted, two-journals-share-one-serial-worker, a-mode-change-is-a-restart.
  Those three files were outside the task's declared writes; the edits are status lines.
- **The CSV.** `APPROVAL_TIMEOUT_S` is 72 h (`72 * 60 * 60` at `driver.py:167`, read) and
  the row now says built; its status went from PARTLY-BUILT to BUILT, because the
  evidence column named only that decision as unbuilt. Paths that no longer exist were
  corrected (`pptmstr/sandbox.py` to `pptmstr/gate/sandbox.py`; `pptmstr/approval.py` to
  `pptmstr/gate`, since `e2cbf78` folded it in; `pptmstr/channels.py` to
  `pptmstr/channels/log.py:11`). The file still parses as 75 rows by 9 columns.
- **Citations of logs that were never committed.** Twelve sites, not eight, reworded to
  cite the record that quotes the measurement: seven in `pptmstr/` (`model.py` 1,
  `driver.py` 3, `transcript.py` 3) and five in four test files. One had no record to
  cite (`driver.py`'s "cancel arrives exactly at the timeout") and now says
  `scripts/verify_hook_timeout.py` measures it. The rule text is unchanged; the edits to
  `driver.py`, `model.py` and `transcript.py` are all inside docstrings and comments
  (run, a diff filtered for non-comment lines shows only docstring wording).
- **`pyproject.toml`.** The comment said `make lint` runs `ruff format --check`; the
  Makefile runs `ruff check` and `black --check`. The comment was fixed; the tooling was
  not.

### 4.6 Archive moves (Table B) (relayed from `t6-archive`)

Done as two commits. First, `tests/test_scripts_stay_out_of_the_real_config.py` walks
`scripts/` recursively (`rglob`), with parametrised ids that are the path under
`scripts/`, and a new test builds a temporary tree with `archive/old.py` to show the
walk descends. Then `probe_unprompted_turn.py`, `verify_lead_turn_during_subagents.py`
and `verify_root_tool_bracket.py` moved to `scripts/archive/` with the same filenames.
`ROOT = Path(__file__).resolve().parent.parent` became one `.parent` longer in each,
or the scripts' path insert, working directory and log paths would have pointed at
`scripts/`. Every citation was re-pointed (the scripts' own usage lines; the test; one
sibling script; two notes; the 2026-08-21 record, two cites including a link; the
2026-09-03 record, which also gains "bundled CLI, 2.1.226" for the root-bracket
measurement, as the audit asked). The conditions held: the three import no siblings, none
is a `sys.path[0]` import target, and the guard collects all three archive paths.

## 5. What was not done, and why

| Item | Status | Reason |
|---|---|---|
| **A5 / PL4**, condense the vector-displays record | skipped | Roughly 700 of its 2,332 lines were read. Nearly every paragraph is a decision with its measured reason and a `[ran]`, `[relayed]` or `[op-run]` attribution, so condensing it would mean rewriting attributions. Kept code and probes cite its §3.6, §7, §8 (slice 4), §10.5, §10.6 and §11.4, so those would stay regardless. The audit rated the row confidence .3. Not attempted beyond the read, for time and faithfulness (relayed). |
| **DS1**, the docstring rule | written up only | `planning/2026-12-02-a-docstring-holds-what-is-true-now.md`, status proposed. No docstring was edited. Its main finding: the audit's "intents, effects, shellscan first" is not supported by its own marker measure. A throwaway count found 0 history markers in `effects.py`'s 420 docstring lines and about 12 in `intents.py`'s 1,056, and the record orders by marker density instead (`driver.py` 49, `worktree.py` 45 and mostly exempt, `ui/typeset/gate.py` 30). The 1,500-4,000 yield is unsupported for those modules. Its marker regexes are rough; the counts are a proxy, not lines saved (relayed). |
| **TE1**, **TE2** and the other TE rows | not attempted | Low confidence (.3) and they rest on name-level sampling. Left for time; each needs a proof that the assertions are the same. |
| **PR2**, strict-dead symbols | not attempted | Not reached in the time. Confidence .7, risk 1, so it is the first row to take next. |
| **SC16** (`with_display.sh`) and **PR22** (black to `ruff format`) | not attempted | Not reached. The PR22 comment half is done (section 4.5); the tooling change is not. |
| Other Table A rows (PL6, PL7, DS2' to DS5, TE3 to TE9, PR8 to PR25) | not attempted | Not reached; each is low confidence, higher risk, or needs an operator consent the audit names. |
| **Table B** rows not moved | skipped | SC8 to SC11, SC14: need write-ups, record edits or the `screenshot` import path first. SC-PC and SC3': move as units with their tests; SC3' needs fixtures moved into tests first. PL1, PL2, PL8: re-pointing citations across records; `channels/log.py:11` cites `2026-10-17-sqlite-inspection`. SC13's `verify_notice_then_opening` and `verify_role_on_gate`: need write-ups. |
| `tests/test_probe_unprompted_turn.py` | kept in `tests/` | The audit counts its 373 lines as moved. It stayed so the classifier keeps its coverage; its load path now points at `scripts/archive/`. Archiving it is a one-line move plus the path fix (relayed, `t6-archive`'s judgement call). |
| **Table C** | untouched | Splash, `fake_driver`, `runmetrics`, the lock machinery, `output.tail`, `bundle193_probe`. The operator's decisions. |
| **§6** | untouched in substance | The gate, sandbox and containment, `shellscan`, `figures/sanitise`, the journal, the session-failure work, the bus/driver seam. The only edits near them are `worktree._lies_inside` (a §8 item) and docstring or comment rewording in `driver.py`, `model.py` and `transcript.py` (section 4.5). |
| **imfeel / imscribe adoption** (audit 5.8) | follow-up | Out of scope for this branch. |
| **Monolith splits SP1 to SP7** (audit §5.5) | follow-up | They delete 0 lines and move about 3,800 between modules, at confidence .3 to .6 and risk 1 to 3. Out of scope. |

## 6. Section 8 items deliberately not changed, and audit statements that proved wrong

### Not changed

- **`ui/digest_pane.py:136-137`, `digest()` called twice per frame.** The two calls
  differ: one is over the whole snapshot and feeds `rest_label`, the other is
  `digest(snap, sid, mark)` and feeds the incident items. It is a per-frame cost and
  removing it changes what is shown (relayed from `t1-correctness`). Deliberate.
- **`settings.read` and `sessions.load_overlay` bypass `ondisk.read_regular`.**
  `read_regular` opens with `O_NOFOLLOW`. A symlinked `settings.json`, as a dotfile
  manager leaves, would start reading as unreadable and `settings.read` would return
  `Loaded(off, BoardLogUnread.FILE)`, turning the board log off silently. Routing them
  through `read_regular` is a behaviour change. **Operator decision.** The correctness
  task suggests following symlinks for these two paths or leaving them (relayed).
- **`bus.py:3862`, the ninth containment predicate (PR13).** Not touched, risk 3.
- **`scripts/figure_render_probe.py:507`**, a `no-any-return` mypy error. It was there
  before this branch, and `make typecheck` does not cover `scripts/`.
- **`_clockwise`, `_convex`, `dashed` in `displaylist_proto.py`.** Stranded: only
  `selftest` uses them, and it asserts them. Kept so `selftest` is unchanged; they could
  go with their asserts (relayed, `t4-a3`).
- **`notes/vector-rendering/probe-displaylist.md`, §3 and later,** still describe the cut
  NativeFigure layer as present. A paragraph near the top says it is in git history at
  `6d89070`; the write-up was not rewritten (relayed).
- **`scripts/figure_probe.py`** imports `numpy` and `resvg_py`, which `pyproject.toml`
  does not declare (read, lines 38-39). Whether to declare them as an extra or archive
  the script is a packaging choice.
- **`worktree.detect()`'s reason text** for the unresolvable case reads "which lies
  inside it", which is slightly inexact for a path that could not be resolved. Left so
  the diff stayed on the one function, in case `feat/easy-spinoff` edits `worktree.py`.

### Statements in the audit that did not hold

- **Table A, PL3, 9,147 lines.** 8,299 deleted; `settle.py` is cited, so it and
  `communities.json` (848 lines) stay.
- **§7, "modules-are-named line 388 says `theme.load_fonts` no longer runs."** Not
  wrong. The record's sentence reads "no longer runs *after the library's faces*", and
  `gate.load_application_fonts` calls `ui_theme.load_fonts()` first and the library's
  faces last (read, `gate.py`, `load_application_fonts`), so the record is accurate.
  `scripts/font_raster_probe.py` still wraps `theme.load_fonts` on an "after everything
  pptmstr loads" premise, and the record's follow-up stands. Left unedited.
- **"Eight comments cite `verify_*.last.txt`."** There are twelve (run: `git grep
  'last\.txt' 6d89070 -- pptmstr tests scripts` gives 13 lines, of which one in
  `scripts/verify_gate_hook_write.py` is `control-last.txt`, an unrelated filename). Two
  planning records still name such logs at HEAD: `2026-11-25-a-mode-change-is-a-restart.md`
  (line 323) and `2026-11-30-follow-ups-after-coordinator-round.md` (line 210).
- **`planning-status.csv` location.** The audit and the spec name `planning/`; the file is
  `planning/2026-11-06-refactor-graph/planning-status.csv`. It was kept when A1 deleted
  the rest.
- **DS1, "intents, effects, shellscan first."** Section 5. Also, the audit says shellscan's
  figures appear in no record; one of them, 2271, appears once at
  `planning/2026-09-17-a-research-policy-reduces-the-orienting-burst.md:554`, as an
  unrelated corpus size (relayed, `t7-ds1`).
- **DS1, line ranges.** The audit's ranges for `containment_settings` (181-222) and
  `TaskAmended` (621-648) end inside longer docstrings. The proposal exempts the whole
  docstring (relayed).
- **The docstring total.** 41,801 lines by `ast`, not the audit's 41,798 (relayed).
- **The commit body of `3326a09`** says the oracle is 14 lines; it is about 17. History is
  not rewritten, so it stands.

## 7. Verification boundary

**Run by the tasks, on the files they touched:** `tests/test_worktree.py` 148 passed;
`tests/test_figure_render.py` 19 passed; the driver, transcript and outbox group 823
passed; `test_provenance`, `test_journal`, `test_layers` and `test_channels*` 644 passed;
the probe, guard and layers group 349 passed; three nearby script tests 127 passed;
`black`, `ruff` and `mypy` on each touched Python file were clean except the pre-existing
errors below.

**Not run here, and not claimed:** the whole-branch test run, `make lint` and `make
typecheck`. They belong to `t9-gate`, which counts them against `6d89070` and names any
new failure. No task ran the full suite. Also not run: the archived scripts (they need a
live CLI or API); `dump` and `selftest` are not covered by any test. `make typecheck`
covers `pptmstr/` only; `typecheck-all` reaches `scripts/` and `tests/`.

**Known type errors that are not new:** 13 in the two archived `verify_*` scripts, the
same count before the move (relayed), and one at `scripts/figure_render_probe.py:507`.

**Nothing pushed.** The branch comes back by the operator's fetch or merge.

## 8. Follow-ups, in the order the audit's confidence and risk suggest

1. **PR2**, strict-dead symbols with their test pins (confidence .7, risk 1).
2. **The `settings.read` and `sessions.load_overlay` `O_NOFOLLOW` decision.** The
   operator picks between following symlinks and leaving the readers as they are.
3. **The remaining script moves.** Each script that derives `ROOT` from `__file__`
   needs one more `.parent` once it is under `scripts/archive/`; check imports through
   `sys.path[0]` (`screenshot`) and cite-and-test each before moving. Table B's SC-PC
   and SC3' move only as units.
4. **PL1 and PL2**, the record archives, rebuilt from the tree and not from
   `planning-status.csv`.
5. **TE1 and TE2**, test parametrisation, only where a coverage run shows the same
   assertions run.
6. **SP1 to SP7**, the monolith splits (audit §5.5): they remove nothing and move about
   3,800 lines, so take one only with a reason beyond size.
7. **imfeel and imscribe adoption** (audit §5.8), after their branch merges.
8. **DS1**, if the operator accepts the rule in
   `planning/2026-12-02-a-docstring-holds-what-is-true-now.md`: start with the modules
   its marker count orders first, and write the `shellscan` measurement into a record
   before shortening that docstring.
9. **A5**, the vector-displays record, if someone is willing to rewrite its attributions
   section by section.
10. **`notes/vector-rendering/probe-displaylist.md` §3 and later,** to say the NativeFigure
    layer is cut, or to move the note to an archive.
