# The lean-cleanup branch: what was cut, what it measured, what was left

**Dated:** 2026-12-02 · **Status:** built. The cuts in sections 1 to 8 are committed on
`chore/lean-cleanup` (base `6d89070`). The branch-wide test, lint and type run is the
board's `t9-gate` and is **not** in sections 1 to 8; see section 7. **Section 9, the
second round, is committed:** eight commits after the first round's last, `28f571f`
(`97bdc26`, `dde43df`, `e59a35c`, `4d3aa39`, `3aaee54`, `556cf75`, `8415b40`, then the
commit that carries this record), and it supersedes the statements marked so in
sections 3, 4.6, 5, 7 and 8. **The first round was re-committed with identical content
(`git diff 7da84fa HEAD` empty) and new shas, so the first-round shas cited in sections
1 to 8 are the originals:** `1a68147`=`4081567`, `830046e`=`4273ba9`, `375671d`=`d337548`,
`6248937`=`b6f5dda`, `75f4deb`=`aad9639`, `f180e56`=`cdf18f4`, `f517d77`=`2e38d8b`,
`11b5508`=`a43bae1`, `4ccb699`=`88371e9`, `f78acb1`=`5dac894`, `3326a09`=`2bd0304`,
`a804c52`=`f34390f`, `ddc8f49`=`bb45b00`, `7da84fa`=`28f571f`. Files edited by several
second-round groups were committed whole with the latest group that touches them. · **Board tasks:** `t8-record` (sections 1 to 8), `u5-record`
(section 9) · **Source:** the lean audit, `research/LEAN-AUDIT.md` (commit `287d21d`,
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
| Moves (Table B) | SC5 and SC13, subset | 0 saved | 0 | 0 | 0 | Three scripts moved (770 + 204 + 261 = 1,235 lines, run `wc -l scripts/archive`), none deleted. The 373-line test did not move (section 5). **Superseded by section 9:** in the second round all three scripts and the test were deleted, and `scripts/archive/` no longer exists. |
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

**Superseded in part by section 9.** The guard-glob commit (`4ccb699`) stands. The three
scripts moved by `ddc8f49` were deleted again in the second round (second round), so
what follows describes the first round's commits and not the working tree.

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
| **Table B** rows not moved | skipped in the first round; **superseded by section 9** for all but SC-PC and SC3' | SC8 to SC11, SC14: need write-ups, record edits or the `screenshot` import path first. SC-PC and SC3': move as units with their tests; SC3' needs fixtures moved into tests first. PL1, PL2, PL8: re-pointing citations across records; `channels/log.py:11` cites `2026-10-17-sqlite-inspection`. SC13's `verify_notice_then_opening` and `verify_role_on_gate`: need write-ups. Of these, the second round did SC8 to SC11, SC13, SC14 and PL2 (as deletions with write-ups, not moves), part of PL1 (7 records archived) and part of PL8 (1 note). SC-PC and SC3' are still untouched. |
| `tests/test_probe_unprompted_turn.py` | kept in `tests/` in the first round; **superseded by section 9** | The audit counts its 373 lines as moved. It stayed so the classifier keeps its coverage; its load path now points at `scripts/archive/`. In the second round the test was deleted with the script it parsed (372 lines, run). |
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
(The two archived scripts are deleted in the second round, section 9, so those 13 no
longer exist in the working tree.)

**Nothing pushed.** The branch comes back by the operator's fetch or merge.

## 8. Follow-ups, in the order the audit's confidence and risk suggest

1. **PR2**, strict-dead symbols with their test pins (confidence .7, risk 1).
2. **The `settings.read` and `sessions.load_overlay` `O_NOFOLLOW` decision.** The
   operator picks between following symlinks and leaving the readers as they are.
3. **The remaining script moves** (superseded in part by section 9: SC5, SC8 to SC11,
   SC13 and SC14 were deleted, not moved). What is left is Table B's SC-PC and SC3',
   which move only as units with their tests. Any script that derives `ROOT` from
   `__file__` needs one more `.parent` once it is under `scripts/archive/`; check
   imports through `sys.path[0]` (`screenshot`) and cite-and-test each before moving.
4. **PL1**, the record archives, rebuilt from the tree and not from
   `planning-status.csv`. (PL2 is done in section 9; seven of PL1's records are moved.
   The rest are listed in section 9.4.)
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

---

## 9. Second round: deletions with summaries

**Status: committed** in eight commits over `28f571f` (the first round's last), listed
under the header. Before they were committed these were working-tree changes over
`7da84fa`, which was the first round's last commit before it was re-committed (header).
The figures below were measured on that working tree. It had 123 entries in
`git status --short`: 52 ` M`, 49 ` D`, 22 `??`. Of the 22 untracked entries, 7 are the
archived records (below), 3 are `REDO-COMMITS.txt`, `REDO-HEAD.txt` and `REDO-NEXT.txt`
(still untracked), and 12 are the sandbox's own placeholder dotfiles and directories
(`.bashrc`, `.claude/` and others), which are not part of this work. `REDO-NEXT.txt`
listed the logical commit groups, one entry per commit, each with subject, body and
paths. It had eight entries: `u2-scripts-a-1`, `u2-scripts-a-2`, `u1-bundles-1`,
`u1-bundles-2`, `u3-scripts-b`, `u4-notes-1`, `u4-records-1` and `u5-record-1` (this
record), committed bundles first. Several files carry hunks from more than one entry (`HANDOFF-advtext.md`,
`planning-status.csv`, `pyproject.toml`, `planning/2026-11-06-modules-are-named-for-what-they-require.md`,
`planning/2026-11-07-apply-dispatches-from-one-table.md`, and others); the entries say
so and name `git add -p`.

**`planning-status.csv` is CRLF and must stay CRLF when committed.** At HEAD all 75 lines
end in CRLF. During the round one builder's rewrite turned the whole file to LF
(relayed from `u3-scripts-b`'s note); at the time of writing 75 of its 75 lines carry a
CR again (run, `grep -c $'\r'`) and `git diff --numstat` shows 28 lines changed, not
75. Stage it by hunk and check `git diff --stat` shows the small count before committing;
a whole-file diff means the endings were lost.

**Basis.** Line counts are **run** from `git diff --numstat HEAD`, `git diff --stat HEAD`,
`git status --short` and `wc -l`, taken at the time of writing. Descriptions of what a
write-up contains are **relayed** from the results of tasks `u1-bundles`,
`u2-scripts-a`, `u3-scripts-b` and `u4-notes-records`, and were not re-read here except
where a heading or a path was grepped (stated). The shas were checked here: each of
`1513a23`, `af8598e`, `e57b027`, `32fb3d3`, `76f2667`, `4f4f3cc`, `6fd7798`, `3e8ea21`,
`66af79e`, `4fa82dc`, `870423b`, `70f2c9b`, `5a547fb`, `f82af9e`, `2de2328` and `fae81fe`
is an ancestor of `6d89070` (run, `git merge-base --is-ancestor`), so `git show
<sha>:<path>` still works after the branch is re-committed or rewritten. They are
main's shas, not this branch's.

### 9.1 What the round decided

The operator's decision, relayed in the task specifications, was to delete the evidence
bundles, the hinting patch and the archived or spent scripts, and not to leave them
archived, on the condition that a summary for posterity is written into the citing record
first and that the bytes stay in git history at a named sha. Table B had priced these as
moves that save no lines; the round turns them into deletions that do. The rule it
follows, which `STYLE.md` now states (section 9.5): a script goes only after the record
that cites it holds its numbers and its version, or says the version was not recorded,
and the record names the commit that holds the script.

Anything a summary could not say faithfully would have been skipped. Nothing was: the
tasks report that every conclusion was already in a citing record or could be written
faithfully (relayed).

### 9.2 What was deleted, moved, kept

Per-file counts are `git diff --numstat HEAD` (run); a file removed with no replacement
is shown as removed lines only.

| Group | What | Removed lines | Where the content went |
|---|---|---:|---|
| Evidence bundles | `planning/2026-10-17-channel-topology/` (9 files) 3,808; `planning/2026-10-17-sqlite-inspection/` (8 files) 3,711; `planning/2026-10-18-peer-message-shape/` (4 files) 1,908 | 9,427 | `## Evidence` in the two-leads record |
| Hinting patch | `planning/patches/advtext-hinting.patch` | 2,033 | section 12 of the rasteriser record |
| Spent probes and their test | `scripts/archive/` three scripts 770 + 204 + 261; `p05_symlinks.py` 89; `tests/test_probe_unprompted_turn.py` 372 | 1,696 | the citing notes and records, with shas |
| One-off scripts, round A | `verify_notice_then_opening` 302, `verify_role_on_gate` 556, `math_probe` 895, `probe_request_stamps` 367, `probe_project_settings` 326, `verify_declaration_units` 203 | 2,649 | the citing records, with shas |
| Measurement and probe scripts | `measure_typeset_advances` 1,570, `measure_typeset_diff` 524, `measure_heading_glyphs` 1,230, `profile_seam` 232, `measure_bash_burst` 852, `probe_pane_layout` 524, `survey_fonts` 878, `probe_pv1_image_tool` 344, `skill_probe` 395 | 6,549 | the citing records and `HANDOFF-advtext.md`, with shas |
| A note | `notes/2026-10-16-lead-handoff.md` | 71 | a 26-line section in the board-graph record |
| **Deleted outright** | | **22,425** | |
| Records archived | seven decision records, moved to `planning/archive/` | 1,516 relocated | kept whole |

The deleted-outright total is 11,460 (bundles and patch) + 10,894 (scripts, p05 and the
test) + 71 (the note) = 22,425 (run, summed from the numstat). The scripts line is
4,345 for the first two script rows (the `u2-scripts-a` figure, relayed, matching 1,696 +
2,649) and 6,549 for the third. `scripts/archive/` and the p05 `probes/archive/`
directory no longer exist (run, `ls`).

**Kept deliberately.**

- **The four vector-rendering notes, 1,118 lines, are not deleted.** `data-graphs` (274),
  `imscribe-seams` (411), `mermaid` (194) and `reactivity` (239) are cited, some with
  section numbers, as the source of `[relayed]` figures by
  `2026-10-18-vector-displays-beside-typeset-text.md` (at least 18 times, relayed),
  `2026-10-22-a-vector-figure-can-be-drawn-not-rasterised.md`, `probe-displaylist.md`,
  `svg-renderers.md` and `imgui-vector-survey.md`. Deleting them would leave those
  cites pointing at nothing. The audit's PL8 called all four "uncited"; that is wrong for
  all four (the audit's own caution, "uncited is not unused", applied). **They are not
  deletions and are not counted as such in the table below.**
- **Only `notes/2026-10-16-lead-handoff.md` went, net -45 lines** (71 removed, 26 added in
  the citing record). Its state section is stale; its nine process lessons were held by
  no other record, so they were written down first.
- **`run_typeset_panes.py` and `screenshot.py`** stay: the real-config guard names the
  first, and kept probes import the second.
- **`planning/2026-11-06-refactor-graph/planning-status.csv`** stays, as in the first round.

### 9.3 Summaries written first, and where

| Deleted | Summary written in | What the summary holds (relayed) |
|---|---|---|
| The three bundles (R1-R5, Q1-Q5, M1-M3) | `planning/2026-10-17-two-leads-in-one-window-share-a-channel.md`, `## Evidence (removed from the tree; in git history at 1513a23)` with one sub-section per bundle | Per bundle: the question, the method (what each script computed), the key figures with the tree they were measured at (`e57b027`), the verdict and the reason for each rejected option, the skeptic findings with their dispositions, and what can no longer be re-derived. It also carries what other records cite by name: the axioms P1 to P14, M2 (a) to (f) and "H+: the pin for `_filed`", and the Q5 link-home reasoning that `channels/log.py:11` points at. |
| The hinting patch | `planning/2026-10-08-an-advance-belongs-to-the-rasteriser.md`, `## 12. Evidence: the patch (removed from the tree; in git history at af8598e)`; its deliverable line and apply instructions now say `git show af8598e:...` | The patch's shape, the API as written, the 36 tests, the two scripts (`pen_rules --hinting`, `ink_by_path`), the docs hunks, and why it cannot apply now (it targeted advtext's core at `a3c589a`, which `HANDOFF-advtext.md` records as deleted). Marked read from the patch and not re-run. |
| `probe_unprompted_turn` and its test | `notes/2026-10-16-does-the-cli-start-turns-unprompted.md` | Keeps the plan for the safeguarded session and says to restore the script from `32fb3d3` first, because the plan runs it. |
| The other archived probes, `p05`, `verify_notice_then_opening`, `verify_role_on_gate`, `probe_request_stamps`, `probe_project_settings` | the records that cite each (the 2026-08-21, 2026-09-03, 2026-10-07 mode, modules-are-named, apply-dispatches, a-role-runs-checks, a-lead-proposes-a-session and 2026-11-30 follow-ups records, and `notes/2026-10-16-adversarial-probes-deferred.md`) | The verdict and the numbers each already held, plus the removal and the sha. Versions only where a record stated one; otherwise "not recorded" (the second notice-then-opening run, the role-on-gate SDK, `p05`, the lead-turn probe). `p05`'s figures (91 bytes, ELOOP x3, boardlog follows) were added to the modules record from its `results.txt`. |
| `math_probe` | `notes/vector-rendering/probe-math.md` | The note was already the whole write-up; it now says the script is gone and how to regenerate its screenshots. |
| `verify_declaration_units` | `planning/2026-09-04-two-mainline-defects-the-autonomous-mode-exposed.md`, `## Defect 1, re-run on the lean-cleanup branch, 2026-12-02` (heading grepped here) | The recipe, and the result of running the script once before it was removed: the write-side half of the defect is fixed (the repository root is carried into `relative_write`); the silent half (`_auto_depends` missing `pptmstr/store.py` against `store.py`) still fires and has no test. |
| The five typeset scripts and `profile_seam` | one table at the head of `HANDOFF-advtext.md` mapping each script to the sections that hold its output | Versions; "profile_seam's library version was not recorded". The mac-install record notes that its table is the last run of three of them. |
| `measure_bash_burst` | `planning/2026-09-17-a-research-policy-reduces-the-orienting-burst.md`, and `planning/archive/2026-09-21-what-is-left-on-the-gate-policy-branch.md` | The claim that the table "is re-runnable" is rewritten: the script is gone and its corpus, the machine's own transcripts, never reproduced the figures. CLI version not recorded. |
| `survey_fonts` | `planning/2026-10-07-font-survey.md` (heading grepped here: the `SET_ASIDE` list is copied there "because the script is gone") | The script's `SET_ASIDE` list (15 prefixes, 23 families, with reasons) and the 16 measured names, which only the script held. |
| `probe_pane_layout`, `probe_pv1_image_tool`, `skill_probe` | `notes/2026-10-16-pane-margins-and-launcher-placement.md`, `notes/vector-rendering/probe-pv1.md`, `probe-skills.md` | The removal and the sha; versions already in the notes (SDK 0.2.168, CLI 2.1.301); imgui-bundle version "not recorded". |
| The 2026-10-16 lead handoff | `planning/2026-10-16-the-board-needs-graph-queries.md`, `## What the lead got wrong that the operator corrected` (heading grepped here) | The nine process lessons. |

**How reliable the summaries are.** The evidence summaries in the two-leads record were
drafted by read-only sub-agents from the bundles and spot-checked: about a dozen figures
were compared with the source, and one paraphrase was corrected. They were **not**
fully re-read against the bundles, and no measured figure was re-derived, because the
probes cannot be re-run without the old trees. The section says so itself, and tags each
figure `run`, `read`, `fetched` or `relayed` as its source tagged it. Treat a figure
there as a pointer to `1513a23`, not as a verified one. The anchor links to the new
`Evidence` headings were built from the heading slugs and not rendered or link-checked.

### 9.4 The decision not to delete the decision records

The task asked for the audit's 16 built records (PL1) and said not to delete any.
`CLAUDE.md` says `planning/archive/` "holds the ones that are built, or that record a
decision rather than work to do; read them for reasoning, not scope", and that a
recorded decision is engaged with rather than re-derived. A built record is exactly
what that directory is for, and git history would keep the bytes but not where a reader
looks. So the built records are **archived, not deleted**, and no decision record was
deleted in this round.

**Seven moved** to `planning/archive/` (1,516 lines, unchanged in count, run `wc -l`):
`2026-09-25-the-model-list-outlives-the-build-that-verified-it` (145),
`2026-10-08-settings-have-one-place` (210),
`2026-09-27-containment-took-the-operators-mcp-tools-with-it` (122),
`2026-10-07-which-fonts-ship` (259), `2026-08-12-needs-you-sorts-two-different-clocks`
(77), `2026-11-07-two-journals-share-one-serial-worker` (368) and
`2026-08-31-sessions-can-be-resumed-and-bookmarked` (335). For each, the task checked the
status line against the tree by grepping the modules and tests the record names
(`model_catalog.py` and five named tests; `settings_dialog.py` and the field-coverage
test; `driver._mcp_servers` and `admitted_connectors`; `ui/typeset/roles.py`; both pin
tests; `serialworker.py` used by `boardsync` and `channels/log.py`; `sessions.py`)
and confirmed none had an open item (relayed). It did not read every section.
**The list is the task's own, built from the tree, because the audit's list is not in the
tree; whether these seven are the audit's records is not checked here.**

**Not moved**, and why (relayed from `u4-notes-records`):

- `2026-08-11-what-it-said-is-a-byte-tail`: still has an open question.
- `2026-10-17-a-sub-agents-spend`: an open live probe.
- `2026-08-22-four-items`: about 9 cites, some in code comments.
- `2026-10-13-a-fleet-that-survives` and `2026-10-13-a-break-glass-command`: about 9 cites
  each; the fleet record's status was not fully verified.
- `2026-11-29-a-session-never-fails-silently`: about 30 cites; left in place on purpose.
- Every record other tasks had just edited, where moving it was not needed.

So the audit's 16 were not all reached. Preferring fully verified moves to the full list
was the task's instruction. The `planning-status.csv` path column still lists 16 records
archived by someone earlier at their old paths (pre-existing; relayed). The task re-pointed
only the seven it moved.

### 9.5 Citations re-pointed

Re-pointed in the working tree (relayed from the four tasks; the grep that confirmed each
is theirs):

- **Bundle citations**, to the Evidence sections or to "git history at `<sha>`": the
  two-leads record's own links; the coordinator-mandate (3), what-a-coordinated-run-measures,
  channels-and-ids, apply-dispatches (3), board-log, two-journals, building-the-inter-lead-channel
  and modules-are-named records; `notes/2026-10-19-lead-handoff.md`;
  `HANDOFF-advtext.md`; and the `pptmstr/channels/log.py` module docstring, which cited the
  sqlite-inspection record for the Q5 reasoning.
- **Script citations**, to the record and the sha: `pptmstr/driver.py` (the
  `probe_request_stamps` comment now cites the probe's run by operator command id, which the
  record already carries), `scripts/verify_lead_turn_via_agent_session.py` (docstring), and
  nine comments in `gate.py` (2), `themes.py`, `diffs.py`, `theme.py`, `detail.py`,
  `review.py`, `views.py` and `tests/test_compose.py`. The `pyproject.toml` fonttools
  comment no longer lists `survey_fonts`.
- **Archived records**: `planning/archive/<name>` in 10 other planning records,
  `README.md` (2), `orchestrator-design.md`, the `pptmstr/ui/settings_dialog.py`
  docstring, the `scripts/verify_resume_containment.py` docstring, and the
  `planning-status.csv` path column (CRLF kept). The moved files' own relative links gained
  a `../` prefix. Four bare-name prose mentions were fixed by hand.
- **`planning-status.csv`**: rows for the bundles, the patch and the scripts now say
  "deleted" and where the summary is; `measure_bash_burst` and `verify_root_tool_bracket`
  were dropped from rows' cited files.
- **`STYLE.md`**: the evidence rule said a runtime claim "has a script in scripts/ that
  produced it" (the file's diff is +3/-2, run). It now says the script may be "in
  `scripts/` or in git history at the commit the doc names", and that a script is removed
  only after the doc holds its numbers and versions.

Production code is touched in comments and docstrings only: 10 `.py` files under `pptmstr/`
and `tests/test_compose.py` take 1 to 8 changed lines each (run, numstat), and
`tests/test_probe_unprompted_turn.py` is removed. No test reads a planning file; the
tests that mention a `planning/` path use fake paths (relayed from `u1-bundles` and
`u4-notes-records`).

**Left as found, deliberately or not reached:**

- `planning/2026-10-07-advtext-sets-the-text.md:365` still restates the old `STYLE.md`
  wording; it is a dated record and was left (relayed, `u3-scripts-b`).
- `results.txt` in the refactor-graph probes keeps `p05`'s old path as a heading, as
  recorded output.
- This record's sections 1 to 8 still name the removed paths as what happened in the first
  round; the rows that would mislead are marked superseded above.
- `verify_declaration_units`' silent half still fires with no test. The record holds the
  recipe. A pinned test is a follow-up, not done.
- The remaining "planning/..." paths that do not resolve are older than this round: 15
  stale CSV rows, one fake string in `tests/test_shellscan.py` and one prose mention in the
  modules record (relayed from `u4-notes-records`).

### 9.6 Audit against measured, second round

"Audit" is the Table B row's moved-lines figure. Table B priced these rows as moves that
save nothing, so the audit's saving is 0 for every row but PL8; the comparison is
the lines the audit named against the lines this round deleted. Measured is `numstat`
(run) or `wc -l` of the deleted file at `HEAD`.

| Row | What | Audit lines | Deleted | Added (summaries, same row) | Net | Note |
|---|---|---:|---:|---:|---:|---|
| PL2 | three bundles and the patch | 11,460 (move) | 11,460 | about 1,570 | about -9,900 (summary files only) | The two summary files add 1,470 (two-leads record, +1,470/-11) and 100 (rasteriser record, +100/-3); the ~30 citation edits elsewhere are not in the net. The bundle net is **about -9,900, not -11,460**: the two-leads record grew from 558 to 2,017 lines (run, `wc -l` of the file and of `git show HEAD:`). |
| SC8 | four typeset measurement scripts | 3,556 | 3,556 | in the HANDOFF table and records | not split out | Equal to the audit's figure. |
| SC9 | five one-off probes | 2,993 | 2,993 | in records | not split out | Equal. `run_typeset_panes.py` (406) not touched. |
| SC13 | four verify scripts | 1,323 | 1,323 | in records | not split out | Equal: 204 + 261 + 302 + 556. Two of them went in the first round to `scripts/archive/`, and are deleted from there. |
| SC5 | `probe_unprompted_turn` and its test | 1,143 | 1,142 | in the note | not split out | The test is 372 lines, the audit counted 373. |
| SC11 | `math_probe` | 895 | 895 | +5/-1 in `probe-math.md` | +4 in that file | The note was already the write-up. |
| SC10 | the two 2026-11-29 probes | 693 | 693 | in records | not split out | Equal. |
| SC14 | `verify_declaration_units` | 203 | 203 | in the 2026-09-04 record | not split out | Equal. Re-run once before deletion (relayed). |
| p05 | `probes/archive/p05_symlinks.py` | not priced by the audit | 89 | in the modules record | not split out | Archived in the first round, deleted now. |
| PL8 | five notes | 1,189 (move) | 71 | 26 | -45 | **1,118 lines not touched:** the audit's "uncited" was wrong for four notes (9.2). |
| PL1 | the audit's 16 built records | 5,017 (move; +3,952 conditional) | 0 | 0 | 0 | 1,516 lines relocated (7 records), none deleted (9.4). The task moved 7 against the audit's 16 and skipped the rest; 9.4 lists what was skipped and why. |

Totals, working tree against `HEAD` (run). `git diff --stat HEAD`: **101 files changed,
1,836 insertions, 24,080 deletions**. That count covers tracked files only, so it counts
the seven archived records as deleted (1,516 of the 24,080) and does not count their
new copies, which are untracked. Corrected for that:

| Quantity | Lines |
|---|---:|
| Deleted outright (9.2) | 22,425 |
| Deleted in edited files (citation and status rewording, the 11 lines in the two-leads record, and others) | 139 |
| Moved to `planning/archive/` (removed and re-added, net 0) | 1,516 |
| Added in edited files: two-leads Evidence 1,470, rasteriser section 12 100, board-graph lessons 26, the rest (citations, shas and write-ups in the other edited files) 240 | 1,836 |
| **Net, whole tree** | **-20,728** |

Check: 22,425 + 139 + 1,516 = 24,080 deletions, matching the stat. Net = -24,080 + 1,836 +
1,516 = **-20,728**. The 11,460 lines of bundles and patch the audit called a move that saves nothing are
about -9,900 after their summaries, and that is the figure to use, not 11,460.

Against the base: `git diff --shortstat 6d89070` (run, tracked files) is **142 files
changed, 2,727 insertions, 37,474 deletions**; adding the 1,516 untracked archive lines
back gives a net of **-33,231** for the branch since `6d89070`, of which -12,825 is the
first round (section 1) and the rest is this one (the first-round figure was taken
before its own record was added, so the two do not sum exactly).

The audit priced PL2 and the SC rows as moves that save 0 lines. As deletions they
remove 22,425 lines before summaries (the first table of 9.2), and the net after the
summaries is the -20,728 above. The figures above were taken before this section and its
`REDO-NEXT.txt` entry were written; this record's own diff is not in them. It is about +310/-12
(run, `git diff --numstat HEAD` on this file, taken after the section was written; the
figure moves by a line or two with each edit to it), so the tracked totals with it are
about 102 files, 2,146 insertions, 24,092 deletions, and the net is about -20,430.

### 9.7 Not run

No test, lint or type check was run for this record, which is markdown. The builders ran:
`tests/test_scripts_stay_out_of_the_real_config.py` and `tests/test_layers.py` (318
passed, `u2-scripts-a`); `tests/test_channels.py` and `tests/test_layers.py` (478 passed,
`u1-bundles`); groups of typeset, theme, detail, review, compose, lock, env_floor, version
and style_probe tests (431, 693 and 941 passed, 1 xfailed, 8 skipped, 19 xfailed,
`u3-scripts-b`), and `black`, `ruff` and `mypy` on `pptmstr/channels/log.py` and `black`
and `ruff` on the other touched Python files (all relayed). `u3-scripts-b`'s full
`pytest tests` timed out at 560 s on a shared machine and `u4-notes-records` ran no test.
The archived scripts were never run live. **The whole-tree run is `u6-gate`'s**: full
parallel and serial test passes, `ruff`, `black`, `mypy`, `lock-gate`, and a check that every
`planning/`, `scripts/` and `notes/` path cited in the tree resolves. Until it reports,
nothing in section 9 is verified beyond the builders' own runs.

### 9.8 Follow-ups added by this round

1. Pin the silent half of the `_auto_depends` defect with a test, or leave the recipe
   in the 2026-09-04 record (`u2-scripts-a`).
2. Refresh the sixteen stale `planning-status.csv` path rows for records archived before
   this round (`u4-notes-records`).
3. The records the task skipped (9.4), each after its open item or its citations are dealt
   with.
4. Whether to re-derive any `Evidence` figure that a later decision comes to depend on:
   the bytes are at `1513a23`, but the probes need the tree at `e57b027` to run.
