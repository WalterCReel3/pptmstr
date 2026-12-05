# Operator communication: what was run, and a manual check for a live window

**Dated:** 2026-12-03 (run 2026-12-04, 00:30 EST) · **Branch:** `feat/operator-communication` at
`a1e4441` (from `main` `6d89070`) · **Board task:** `gate` · **Governs:** the commits listed in
`planning/2026-12-03-the-operator-keeps-one-question-in-view.md`, "What landed".

**No live UI was checked.** Nothing here has been drawn in a window: this session has no display, must
not run or restart pptmstr (it is running), and the tests fake or skip the ImGui calls. Every step in
the manual check below is therefore unverified; the first part says what *was* verified, so the second
can be read as what is left.

---

## Part 1 — What ran (run unless marked read)

Run from the worktree with its `.venv`, as `CLAUDE.md` and the `Makefile` define them. Logs were
written to `$TMPDIR/gate-*.log` and are not kept in the tree.

| Command | Result |
|---|---|
| `make test` | exit 0. Parallel pass (`-n auto --dist worksteal -m "not serial"`): **24703 passed, 15 skipped, 23 xfailed**, 104.72 s. Serial pass (`-m serial`): **47 passed**, 24741 deselected, 20.61 s |
| `make test IMSCRIBE_NO_TYPESET=1` | exit 0. Parallel pass: **23570 passed, 1168 skipped, 3 xfailed**, 99.21 s. Serial pass: **47 passed**, 24741 deselected, 18.86 s |
| `make lint` | exit 0. `ruff check pptmstr scripts tests`: all checks passed. `black --check`: 491 files unchanged |
| `make typecheck` | exit 0. `mypy pptmstr`: no issues in 161 source files |
| `make lock-gate` | exit 0, but **vacuous**: "there is no release lock yet (requirements-dev.lock)"; the target passes where no lock exists |
| `git diff --stat 6d89070..HEAD -- pptmstr/gate` | one file, `pptmstr/gate/rows.py`, 109 insertions and 19 deletions |

Not run: `make check` as one target (its parts were run separately, as above); `make typecheck-all`
(outside `check` by the Makefile's own choice); `make verify` (the bash differential probe, for
`_split_segments`, which this branch did not touch, read); `make shot` / `make smoke` / `make run` (a
window).

What the typeset-off run means: 1168 skipped against 15 is 1153 more skips, which by the run's design
are tests that need the library (not itemised here), so they did not run in that pass. The 15 skipped and 23 xfailed in the normal pass are as the suite marks
them; they were not individually inspected.

The tests ran against `imscribe 0.2.0` and `imtypeset 0.4.3.192900` (the installed pair, from
`/home/wreel/Source/pptmstr/.venv`'s site-packages), per the run's own header lines.

### The gate is display-only (read)

`pptmstr/gate/rows.py` is the only file changed under `gate/`. Its diff changes `_text_lines`,
`_option_lines`, `_source_lines`, `raised_decision` and a new `_body_lines`, all of which return
`DecisionLine` tuples for DETAIL and the inbox. `raised_decision`'s docstring says "**Display only.**
... the gate's disposition is `classify`'s, which does not call it", and `grep` confirms the only
callers of `raised_decision` are `ui/inbox.py` and `ui/detail.py`. No allow, deny or hold decision
reads it. The branch also touches `pptmstr/model.py` (limits constants, `options_read`,
`sources_read`), which the gate reads for display; whether those functions changed what `classify`
sees was not traced.

### ImGui calls whose return value is used (read, checked against the installed signature)

Several builders reported that faked ImGui mocks hid bugs (`imgui.selectable` returns a tuple). Checked
every added line in `git diff 6d89070..HEAD -- pptmstr` that uses an `imgui.*` return value, against
`imgui_bundle 1.92.900`'s real signatures (printed from the installed module):

| File, call | Real signature | Use | Matches |
|---|---|---|---|
| `attention_banner.draw`: `imgui.selectable(label, False)` | `-> tuple[bool, bool]` | `clicked, _ = ...` | yes |
| `attention_banner.draw`, `compose.said_why`, `widgets`: `imgui.is_item_hovered()` | `-> bool` | `if ...` | yes |
| `question_card._options`: `imgui.button(label)` | `-> bool` | `if ... and not taken` | yes |
| `question_card._options`: `imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled)` | `(flags: int = 0) -> bool` | `if ...` | yes (flag is an int-compatible enum) |
| `question_card.draw`, `command_view`, `digest_pane`: `imgui.begin_child(id, ImVec2, child_flags, window_flags)` | `-> bool`; flags are `int` | `if ...:` with `end_child()` after the block in all three | yes; `ChildFlags_.borders` and `WindowFlags_.horizontal_scrollbar` exist (values 1 and 2048) |
| `question_card`, `attention_banner`, `compose`, `widgets`: `get_content_region_avail().x`, `calc_text_size(label).x` | `-> ImVec2` | `.x` | yes |
| `question_card`: `get_text_line_height_with_spacing()`, `get_style()` | `-> float`, `-> ImGuiStyle` | arithmetic | yes |
| `author_views._turn`: `get_frame_count()` | `-> int` | `int(...)` compared to a stored int | yes |
| `digest_pane.draw`: `imgui.tree_node_ex(label, flags)` | `-> bool` | `if ...:` with `tree_pop()` inside | yes (this call is not new in the diff) |

No mismatch found. Two things this does not cover: the fakes in the tests (a test that fakes
`selectable` as returning a bool would pass against wrong code, and was not looked for), and calls whose
return value is discarded, which cannot be wrong in this way.

`question_card.draw` wraps the body's child in `push_id`/`pop_id` and balances
`push_text_wrap_pos`/`pop_text_wrap_pos` inside the `begin_child` block, so a closed child (`False`)
does not pop a wrap it did not push. Read, not run.

---

## Part 2 — Known limits and operator calls, to look at in the window

These are what builders and this read of the code say will show. None was seen.

1. **The banner is hidden when empty, so the composer may move one line** as the banner appears and
   goes (`attention_banner.draw` returns without drawing a line). **Operator's call:** whether to
   reserve one line for it always. This note does not decide.
2. **The card is not clamped in a short window.** Its body is `CARD_BODY_LINES = 12` lines high,
   fixed, plus its header, option buttons (at least one line), the answer box, the buttons and the
   composer note. In a short window the scrollback gets what is left (`_scrollback_height`) and
   may be small or none.
3. **The second press adds one or two lines inside the card** (`confirm_lines`: one line, and a
   second in the warning colour when what is sent will not reach the asker by itself), so the
   composer below it moves by that while the second press is armed.
4. **New horizontal-scrollbar children** in `command_view` (the command row body) and the digest
   pane. A table or code block wider than the child scrolls inside it.
5. **A table in a typeset text still widens the whole log**, since imscribe 0.2.0 has no per-block
   scroll (planning record Part 8, for the imscribe lead). Notices, tool lines and ERROR lines now
   wrap instead.
6. **Tool and ERROR lines now wrap and lose drag-select** (they are drawn as wrapped text where
   they were selectable text before). Whether that loss matters is the operator's.
7. The overnight batch of approvals is design only; nothing to check.

---

## Part 3 — The operator's manual check

Do this in a window on a scratch session, not a working one. A session whose lead you can ask to
call `raise_decision` is needed; where it says "ask the lead", type it into that session's composer.
Check the typeset switch in settings is on, and repeat the typeset steps once with
`IMSCRIBE_NO_TYPESET=1` in the environment pptmstr is started with (step 21).

**A. One decision, raised and answered through the card**

1. Focus a scratch session (its lead idle or at rest). Look at the line above the composer and note
   where the composer's top edge is.
2. Ask the lead: "Call `raise_decision` with a one-line `question`, and a Markdown `body` of
   about thirty lines: a heading, a paragraph of context, a bullet list of two options with their
   consequences, a fenced code block, and a recommendation. Give two `options` that are plain
   labels (`yes - go ahead`, `no - leave it`). Leave `blocks`, `reversible`, `if_unanswered` and
   `sources` out."
3. A card should appear **between the log and the composer**, with a rule above it and a header
   line `question from <role> · <age>` (plus a channel marker where it came by a link).
   Expect the body to be typeset Markdown behind the author bar (a bar down the left edge that the
   pane's own lines do not have), in a bordered box of fixed height, scrolling inside if longer than
   about 12 lines. Look for: headings demoted below the pane's own; the code block not widening the
   whole log; no sideways scroll of the log itself.
4. Below the body: one button per option, then the answer box, `send answer...` and `dismiss...`, and
   a dim line saying a message typed in the composer below does not answer this.
5. Click `yes - go ahead`. It should **fill the answer box and arm the second press**; it must not
   send. The option buttons should grey out, and hovering one says to clear the box to pick one.
6. The box turns read-only; above the buttons a line `send this to <role>? answers can't be
   changed.` appears, with `send` and `keep editing`. Note the composer moved by one or two lines
   (known limit 3). Click `keep editing`, confirm the box is editable again, then `yes - go ahead`
   and `send`.
7. The card should go. Confirm the asker received **exactly the option's words** (ask the lead what
   `read_decisions` returned), and that it was woken with the answer.

**B. Queued questions, and nothing pushes the card away**

8. Ask the lead to raise **three** decisions in a row, with different questions. The card should show
   **the oldest** with `2 more waiting` in its header. It must not swap to the newest as they arrive.
9. While the card is up, push things at the session: type a message in the composer (it goes to the
   session and must not answer the question); ask the lead to run a command that prints a lot; have
   another session's lead end a turn; cause a wake or a notice of pptmstr's (for example interrupt and
   resume). Scroll the log hard. The card must stay exactly where it is, with the same question and
   the same body scroll.
10. Answer the first. The next should show at once, header `1 more waiting`, with its body scrolled to
    the top. Answer it and the last; the card goes after the last.
11. Type half an answer in the box, then change focus to another session and back. The card should
    be the same question, with the draft kept.

**C. The banner: held wakes and approvals**

12. Provoke what the banner counts, in a session other than the one in focus if you can: a tool call
    that the gate holds for approval, and, if a link is set up, a wake held by the link's wake limit.
    Focus the session of the scratch lead. One line, inked in the awaiting colour, should appear **above the card** reading like
    `1 approval, oldest 2m10s · 1 link wake held, oldest 12m00s`, one line, clipped with `...` at
    the pane's width with the whole in its tooltip. Check: the age ticks; clicking it moves NEEDS YOU's
    cursor to the oldest row and brings DETAIL in front; a decision or an ended turn of the *focused*
    session is not counted (it is the card's, or the composer's). Resolve every row and the line
    should vanish. Look at whether the composer jumps by one line as it appears and goes (known limit 1),
    and record whether you want a line reserved.

**D. Wrapping and the sideways overrun**

13. Narrow the pane. A long notice of pptmstr's, a long tool line and an ERROR line should each wrap
    at the pane's width, with **no horizontal scrollbar on the whole log**. Drag-selecting a tool line
    or an ERROR line is expected not to work any more (known limit 6): say whether that matters.
14. Have the lead print a Markdown table wider than the pane in an ordinary reply. Expect the whole
    log to scroll sideways (known limit 5: imscribe's limit, not this branch's), and a long unbroken
    code block to scroll within its own block if the library draws one.
15. Open a command row with a long reason, a wide undo, or a table in its text, and the DIGEST pane
    with an agent row carrying a wide table. Each should scroll sideways inside its own box (the new
    horizontal-scrollbar children) and not move the pane.

**E. The composer line**

16. Look at the one line over the composer in each state, in a narrow pane: the session spawning
    (`spawning - not connected yet; a message comes back`); mid-turn (`<state> - a message now joins
    this turn or runs next`); awaiting you (`this session is waiting for you`); supervising (`supervising
    - a message is read now`); while pptmstr's own notice is being answered (`<state> - held until
    pptmstr's notice is answered`); and an ended session (`session <state> - it can no longer be
    messaged`). **Every one must be one line**; cut with `...` when the pane is narrow, with the whole in
    a tooltip. Watch the input box through each change: it must not bounce.
17. Send a message to a spawning session so it is handed back. The reason over the box should be one
    line; with two or more reasons it reads `<first> (+N more)`, with the whole in a tooltip.

**F. Older and unusual decisions**

18. Open a decision raised before this branch (a restored one, with `situation`, `options` as
    objects and `sources`) in the inbox row, DETAIL and the card. It should still render, with its
    headings, and its answer buttons should be its options' choices.
19. Short window: shrink the window's height until the SESSION pane is a few lines high with a card
    open. Record what is left of the log, and whether the answer box and `send answer...` stay
    reachable. The card is not clamped (known limit 2), so this may be unusable; it is the operator's call
    whether to clamp.
20. Raise a decision whose `question` has two lines, or a `body` over the limit. The agent should be
    told in the refusal, **all problems at once**, not one at a time. For a held `raise_decision` (a
    session that needs approval to call it), the approval row should draw the body and say what the bus
    would refuse.

**G. Without the library**

21. Start pptmstr with `IMSCRIBE_NO_TYPESET=1`. Repeat steps 2-7 and 13-15. Every text should be
    drawn whole in ImGui's text behind the same author bar, wrapped; no pane should be empty or
    blank where a typeset one was.

**Record in the answer:** which steps passed, which did not and what was on the screen, and the
operator's calls on: the banner line (reserve or hide), the unclamped card in a short window, the
second press's extra lines, and the lost drag-select on tool and ERROR lines.

---

## Not run, and why

No window (no display, and pptmstr must not be run from this session); the wake and approval banner,
the card, the composer line and every scroll box were therefore never drawn. `make lock-gate` passed
vacuously. The `gate/` claim and the ImGui signature check are by reading, with the signatures printed
from the installed `imgui_bundle`, and did not include the tests' fakes.
