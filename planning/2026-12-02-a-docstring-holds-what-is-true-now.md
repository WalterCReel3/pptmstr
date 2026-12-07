# A docstring holds what is true now; the record holds when and how much

**Dated:** 2026-12-02 · **Status:** proposed, nothing built. No docstring was edited
for this record, and none is to be mass-edited under it. The operator has not ruled
on the rule. · **Board task:** `t7-ds1` on branch `chore/lean-cleanup` ·
**Source:** the lean audit, `research/LEAN-AUDIT.md` §5.4 and Table A rows DS1–DS5
(commit `287d21d`, outside this repository; **relayed** except where marked).

**Basis key.** **run** means executed and its output read. **read** means code or
records read and nothing run. **relayed** means taken from the audit and not checked
here.

---

## 1. The rule

> Dated history and measurements live in planning records. A docstring states the
> constraint that holds now, in one sentence per live constraint, and cites the
> record by path for the reasoning and the figures.

Concretely:

- **Keep in code** a measured fact that justifies a branch, with the tool version it
  was measured on: `worktree.py`'s "Measured on git 2.39.5" and `cli_version.py`'s
  floor. The version is what lets the next reader decide whether the fact has
  expired.
- **Move to the record** dates ("on 2026-09-21"), command and decision ids ("Decided
  11", "sb-4"), script and log paths, "used to" and "was removed" narration, and
  corpus figures that were gathered once.
- **Where a measurement lives only in a docstring, write it into a record first,**
  and only then shorten the docstring. Cutting first loses it.
- **No line cap.** A cap would cut live hazard text; `worktree.py`'s module docstring
  is 137 lines and nearly all of it is a live constraint (relayed).
- **A duplicate check** beside the marker check (section 5).

This is mostly a rule the repository already has. `CLAUDE.md` ("comments describe the
code as it is, not as it was") and `STYLE.md` §4 state the tense test and its
exception: a decision whose reasoning is not visible from the result stays. What the
proposal adds is the other half, which neither says: where the history goes instead
(a record, cited by path), and that a figure found only in a docstring is moved before
it is cut. The tension the audit names is real. `CLAUDE.md` also says decisions live
in the repository with their reasoning, and a docstring is in the repository. The
resolution is that "the repository" there means the records, and the docstring points
at them.

## 2. What is exempt, and why

The audit's section 6 lists the docstrings and comments that DS1, DS2' and DS3 would
otherwise collide with. Each is live hazard text. None is a target of this rule.

| Where | What it holds | Checked here |
|---|---|---|
| `gate/sandbox.py:containment_settings` (docstring, audit cites 181–222) | the no-merge trap between `settings` and `ClaudeAgentOptions.sandbox`, `autoAllowBashIfSandboxed` defaulting to true, credentials scoping | `def` at 177; line 181 is the no-merge paragraph and 222 falls inside the `autoAllowBashIfSandboxed` bullet, with live text (`credentials.files`) continuing after it, so the cited range is part of the docstring and the whole docstring is exempt (**read**) |
| `intents.TaskAmended` (docstring, audit cites 621–648) | who may declare and claim a task, so who can amend one | class at 621; line 648 ends a paragraph on `store.tasks._claim_refusal` and the docstring continues with the operator's open question, so the whole docstring is exempt (**read**) |
| `tree.lies_inside_checkout` (docstring, audit cites 128–148) | the fail-closed containment rule: resolve both sides, compare components, an unlocatable path answers yes | function at 110; the "unlocatable path answers yes" paragraph is in the range (**read**) |
| `gate/policy.py` 59–66 (a comment block in `Policy`, not a docstring) | why egress stays denied under the permissive rung: `WebFetch` pairs with an admitted `cat` into a read-then-send | lines 59–65 say so, and 66 is the comment's blank line (**read**) |
| `gate/tools.py` 21–24 and 38–40 (comments) | why `_BUS_SERVER` is spelled rather than imported; why `launchrequest` is in no table | 21–24 and 38–41 confirmed (**read**) |

`DS3` (cut docstring text a test already pins) has no confirmed example left: its one
example, `tree.py:136–138`, is the "Components, not characters" paragraph inside
`lies_inside_checkout`, and `tests/test_tree.py` does pin it
(`test_a_sibling_sharing_a_string_prefix_is_not_inside`, at line 214). A test that pins
the behaviour does not make the sentence explaining it redundant. This record
proposes nothing for DS3.

Also out of scope: `ui/splash.py` (dormant, an operator decision, Table C) and
everything in audit section 6 not listed above.

## 3. The evidence, and how far it can be trusted

| Claim | Figure | Basis | Verified here |
|---|---|---|---|
| Total docstring lines | 41,798 | **run** (audit) | 41,801 by `ast.get_docstring` over `pptmstr/**/*.py` today (**run**); the 3-line gap is counting method |
| Highest docstring volume | `intents.py` 1,056; `effects.py` 420; `shellscan.py` 242 | **run** (audit) | 1,056 / 420 / 242 exactly (**run**) |
| Lines in docstrings that carry a history marker | 8,555 (class C) + 2,433 (class B+C) | **run** (audit) | the audit's `docstring_markers.tsv` sums to those two figures; I did not re-derive its classifier (**read**) |
| That figure is an upper bound | 7 of the 10 top-marker blocks were majority live text, the other 3 were 41–47% live | **read** (audit sample) | not re-sampled |
| Yield | 1,500–4,000 lines deleted, a similar amount moved to records | **inferred** (audit), confidence low | not verifiable without doing it |
| `shellscan.py`'s figures live only in the docstring | 2335, 3.51%, 4.84%, 2271, 439, and the 2026-09-21 reversal | **read** (audit) | **mostly confirmed** (below) |
| `gate/policy.py:inherits_to_subagents` repeats itself | 175–177 repeat 150–152 | **read** (audit) | confirmed: both read "A property of the rung, so it lives beside the rung rather than in the driver: it is decided by what the rung rests on, and `assert_never` makes a … rung say which answer it takes" (**read**) |
| `ui/health.py:4–9` is defect archaeology | 6 lines | **read** (audit) | confirmed: it says the old DETAIL pane "was misnamed", that ``UsageRollup`` "was rendered by no widget" and that ``transcript_path`` "was recorded and never read" (**read**) |
| `gate/__init__.py:4–25` duplicates the import list | 22 lines | **read** (audit) | the package map is there and is accurate (**read**); whether it duplicates the imports is a judgement I did not settle |

**shellscan, in detail.** `shellscan.py:17–19` and `:112` give 2335 calls and the
3.51% to 4.84% admit rates; `:27` and `:343–354` give 2271 calls and `grep` as 439 of
them. A grep of every `planning/*.md` finds none of 2335, 3.51, 4.84 or 439. It finds
2271 once, in `planning/2026-09-17-a-research-policy-reduces-the-orienting-burst.md`
near line 554, as the corpus size of a different measurement that the record notes did
not reconcile (2271 reported against 2105 found). That is not the `grep` measurement.
So the audit's claim holds for four of its five figures, and the fifth is a number
that appears elsewhere for another purpose. The two reversals dated 2026-09-21
(separator support; `grep` back in the table) are recorded nowhere but the module.
The 2026-09-17 record's amendment of 2026-09-21 is about a different change (the
research policy's revoke boundary).

### The audit's ordering is not what its own measure says

The audit proposes `intents.py`, `effects.py` and `shellscan.py` first because they
have the most docstring lines. A count of history markers inside docstrings, run on
this tree (script in section 5), says something different:

| Module | Docstring lines | dates | "measured" | "used to" / "was removed" / "no longer" | git/CLI versions |
|---|---|---|---|---|---|
| `intents.py` | 1,056 | 4 | 2 | 6 | 0 |
| `effects.py` | 420 | 0 | 0 | 0 | 0 |
| `shellscan.py` | 242 | 3 | 2 | 0 | 0 |
| `worktree.py` | (module docstring 137) | 3 | 31 | 1 | 10 |
| `gate/policy.py` | | 11 | 0 | 2 | 0 |
| tree-wide | 41,801 | 238 | 255 | 102 | 26 |

(**run**, regexes in section 5.) **Correction:** the `date` regex also counts a citation
such as `planning/2026-09-21-...md`, and a record path is the form this very rule
prescribes (section 1), so the column punishes the cure. Re-run on `6d89070` with record
paths (`planning/` and `notes/` names, `archive/` included) removed first, the tree-wide
dates fall from 233 to 71 (my count, which is 5 under the 238 above for a reason I did not
trace), `intents.py` from 4 to 0, `worktree.py` from 3 to 1 and `shellscan.py` from 3 to 2;
`gate/policy.py` stays at 11. The other three columns do not move. `shellscan.py`'s dated
history is mostly not in its docstrings at all: 13 of the 16 lines in the file that carry a
date are `#` comments, and 3 are in docstrings. Counting by docstring leaves it out of the
count. `effects.py` has no marker at all, and `intents.py`
has a dozen across 1,056 lines. Large and prose-heavy is not the same as historical.
The modules with the most markers are `driver.py` (49), `worktree.py` (45, mostly the
exempt "Measured on git 2.39.5" kind), `ui/typeset/gate.py` (30), `model.py` (28),
`ui/launcher.py` (28) and `app.py` (27). A marker count is a poor proxy for lines
saved, since one dated sentence can sit inside a paragraph that is otherwise live. But
it is the only measure the audit itself names for DS1, and it does not point where the
audit's list does. **This record therefore recommends ordering by marker density, not
docstring volume, and treating the audit's "1,500–4,000" as unsupported for those
three modules until a pass shows otherwise.**

## 4. How to apply it, module by module

Do it one module per change, so each is reviewable alone and revertible alone.

1. **Count first.** Run the measure in section 5 for the module. If it has fewer
   than about a dozen markers, do nothing; the file is not the problem.
2. **For each hit, classify the sentence** as one of: *live constraint* (keep, drop
   only the date or id); *measurement that justifies a branch* (keep it with the
   tool version); *measurement found nowhere else* (write it into a record first);
   *history* (cut, or leave one sentence plus a record path).
3. **Write the record before the cut.** `shellscan.py` is the case: its figures, and
   the 2026-09-21 reversals, belong in a planning record of their own; the module
   keeps the current table's reasoning and cites it.
4. **Order:** `driver.py`, `ui/typeset/gate.py`, `model.py`, `ui/launcher.py`,
   `app.py` by marker density; then `shellscan.py` (for the missing record, not
   the line count); `intents.py` and `effects.py` only if their count says so.
   `gate/policy.py:inherits_to_subagents` first of all, since the duplicate is
   a plain defect whatever the rule decides.
5. **Small items that need no rule:** `ui/health.py:4–9` and the `gate/__init__.py`
   package map (audit row DS-small, about 28 lines).
6. **Never edit** anything in section 2.

## 5. How to measure

The rule is checked by counting, so that a later pass can tell whether it did
anything. The script below is what produced the table in section 3. It was a
throwaway and is not in the tree; this record proposes nothing be added to
`scripts/` or the gate for it.

```python
import ast, re, sys, pathlib, collections
pat = {
    "date": re.compile(r"\b20\d\d-\d\d-\d\d\b"),  # counted after removing `record`
    "measured": re.compile(r"\bmeasured\b", re.I),
    "used to": re.compile(r"\bused to\b|\bwas removed\b|\bno longer\b", re.I),
    "version": re.compile(r"\bgit \d+\.\d+(\.\d+)?\b|\bCLI \d+\.\d+\.\d+\b|\bv\d+\.\d+\b"),
}
record = re.compile(r"(?:planning|notes)/(?:archive/)?20\d\d-\d\d-\d\d-[\w.-]+")
# for every Module, ClassDef, FunctionDef and AsyncFunctionDef under pptmstr/:
#     d = record.sub("", ast.get_docstring(node, clean=False))   # for the date count only
#     count each pattern's findall(d), per file
```

- **Baseline today (run):** 238 dates (71 with record paths removed, as above), 255 "measured", 102 "used to"-class phrases,
  26 version strings in 41,801 docstring lines.
- **Success** is a drop in dates, ids and "used to" with "measured" and versions
  roughly unchanged, because the rule keeps the second pair. A drop in "measured"
  means a branch-justifying measurement was probably cut.
- **The audit's proposed lint** (an `ast` script that fails on these patterns) is not
  proposed here. These words are legitimate in live text, as the exempt rows show, so
  a hard failure would force the wrong edit. If a lint is wanted, make it report and
  never fail, and say so.
- **The duplicate check** is a separate and cheaper test: two sentences of 15 or more
  words that appear in two docstrings of one module. `inherits_to_subagents` is the one
  known hit.

## 6. The risk

- **A live constraint is cut because it carried a date.** The audit's own sample found
  the markers are 41–100% live text per block. The mitigation is to remove the date,
  not the sentence, and to leave the exempt rows alone.
- **A measurement is lost.** Cutting before recording it. Mitigation: step 3 of
  section 4, and review against the diff, not the result.
- **Churn on files other branches are editing.** `app.py`, `driver.py` and `worktree.py`
  are all large and busy. A docstring pass over them conflicts with feature work.
  Do those last, or one function at a time.
- **The yield may not be there.** Section 3 shows it is already doubtful for two of
  the three named modules. The expected value is low confidence, and the cost of a
  pass is a reviewer reading every changed docstring against its record.
- **Pointers rot.** A docstring that says "see the record" is only as good as the
  record's path. Planning records get archived (`planning/archive/`), and no test
  asserts a planning path exists (relayed). Citing the path with its `archive/`
  location when that applies is the existing practice; this rule inherits it.

## 7. What this record did not do

- **No docstring, comment or source line was edited.** The only file added is this
  one.
- It did not run the audit's classifier or re-sample its ten blocks. The 8,555 and
  2,433 figures are relayed.
- It did not write the `shellscan.py` measurement record that section 4 calls for.
- Line numbers in section 2 were read against this tree at commit `88371e9`. Both
  `containment_settings` 181–222 and `TaskAmended` 621–648 end inside a longer
  docstring, so the exemption is stated for the whole docstring.

## 8. What is asked of the operator

Whether to adopt the rule in section 1. If so, the first pass is
`gate/policy.py:inherits_to_subagents` (a duplicate) and a record for `shellscan.py`'s
figures; module passes follow only where the count in section 5 justifies them. If not,
`STYLE.md` §4 already says all of this except the "move it to a record" half, and nothing
here needs doing.
