# The operator keeps one question in view, and what agents write is readable

**Dated:** 2026-12-03 · **Status:** built on `feat/operator-communication` except what
"Remaining" below lists; not yet seen in a live window; the pinned card of Part 1 was withdrawn on 2027-01-01,
see the last section; the ask-in-the-reply guidance of "Built by `guidance`" was superseded on 2027-01-01 by
`2027-01-01-every-operator-question-is-a-decision.md` (dq-4c16d0cb7601), see the last section · **Board task:** `plan` (this
record); it governs `wrap`, `composer`, `body`, `decview`, `card`, `authors`, `banner`,
`guidance` and `gate` · **Requested by:** the operator, 2026-12-03, in four statements quoted
under "The problem" · **Source of the requirements:**
the coordinator's dogfood evidence log of 2026-11-25 (not in this repository) §§12, 13, 19, 22,
23, 24, read-only · **Engages:**
[`2026-11-30-decisions-reach-the-operator.md`](2026-11-30-decisions-reach-the-operator.md)
(its R1–R3 made `situation`, `options` and `sources` required; this record reverses that and
keeps R5–R8),
[`2026-11-30-follow-ups-after-coordinator-round.md`](2026-11-30-follow-ups-after-coordinator-round.md)
§1 (proposed that a question asked in conversation take a decision row's shape; the operator's
words below overturn it),
[`2026-10-16-an-answer-wakes-its-asker.md`](2026-10-16-an-answer-wakes-its-asker.md) (the
answer's wake, unchanged),
[`2026-08-22-an-approval-parked-overnight-is-not-a-wedged-host.md`](2026-08-22-an-approval-parked-overnight-is-not-a-wedged-host.md)
(§19's neighbour), and
[`archive/2026-10-20-an-address-in-a-reply-opens-in-its-handler.md`](archive/2026-10-20-an-address-in-a-reply-opens-in-its-handler.md)
(what a click on a link in an agent's text does).

**What landed** (`git log 6d89070..HEAD --oneline`; the board task each commit closed is in
brackets; the sections "Built by …" at the end say where each chose):

- `3437c1c` this record [`plan`]
- `5eb355d`, `1ddf49f`, `5b17772` notices, tool lines, errors and compactions break at the
  pane's width; the wide-log scrollbar test is about a table [`wrap`]
- `74ed6f4` the composer's state line and its given-back reason are one line each [`composer`]
- `19211a6` a decision is raised as one Markdown body under a one-line question; the older
  shape still draws [`body`]; `657401a` the approval row for a held `raise_decision` draws the
  body and changes nothing the gate decides [`gaterow`]
- `4e72d86` a decision's texts are typeset in the inbox row and DETAIL [`decview`]
- `ae412f4` the open question is pinned above the composer until answered [`card`]
- `0d12f15` command rows, `fc065f9` the digest (with its own `Pane.DIGEST` switch), `028fcc2`
  a write request's requester text, each typeset behind the bar [`authors`]
- `5b8c360` one line above the card says what else waits on the operator, and for how long
  [`banner`]
- `bcdd96f` agent guidance: ask in the reply, one question at a time, raise only what must
  outlive the conversation [`guidance`]

**Remaining** (none of it is built):

- **For the imscribe lead:** per-block horizontal scrolling for a code block or table (Part 8);
  until it exists a wide table scrolls its whole document.
- **`send_to_peer` and `request_command`, one refusal for all problems:** `send_to_peer` collects
  the problems in its arguments' own shape; a missing required field is still refused by the
  server's schema check, one at a time, and `request_command`'s refusals in `commandbus` still
  stop at the first problem (see "Built by `guidance`").
- **The overnight batch of approvals** (6.2): design only, unbuilt; which of the three designs,
  if any, is the operator's.
- **The banner is hidden when empty,** so it moves the composer by one line as it appears and
  leaves; whether that bounce is acceptable is for the manual check (see "Built by `banner`").
- **`gate`:** the full test run, lint and type checks, and the operator's manual check note are
  not among these commits; nothing here has been seen in a live window.

**Basis key.** **read**: established by reading the named file in this worktree at `HEAD`
(`6d89070`) or in the working tree; nothing executed. **run**: executed here and the output
read. **relayed**: from the task's text or the feedback file, not checked here.

**What was run.** Read-only `grep`, `sed`, `ls`, `git show HEAD:…` and `git diff --stat`; one
`pytest` over `tests/test_decision_view.py`, `tests/test_decision_fields.py`,
`tests/test_decisiontext.py` and `tests/test_decision_restore.py` (**run**: 238 passed, 4 s,
with the `wrap` and `composer` builders' uncommitted edits in the tree); one `python -c` listing
`imscribe.BlockKind` on the installed 0.2.0 (**run**). **Nothing was drawn.** No pane was
opened, no tool was called with the proposed fields, and no live window was seen. Every claim
below about what a pane looks like is **read** from the code that draws it.

---

## The problem, in the operator's words (relayed)

> "The decision detail is pretty rough with formatting. Let's move to more imscribe usage."

> "I've given feedback about questions posed to the user needing more context. It was
> profferred that markdown interaction with individual questions would help but now they're all
> "raise decision" and written in a very opaque way. This needs fixing."

> "you just came back to spamming all the questions only to get buried in the transcript again."

> "the text feels good and context is given. I think just knowing that you need to keep the
> operators attention is getting lost."

Two defects, and the second is the one the operator named last. **What agents write is drawn as
raw text in a form that invites jargon** (§22, §24.2), and **a question, once asked, is not kept
in front of the operator until it is answered** (§24.4–5). The first is a renderer and a schema.
The second is a place on screen and a rule for agents.

## The answer in one paragraph

A **question card** sits in `SESSION`, between the scrolling log and the composer, outside
anything that scrolls. It shows the oldest open decision of the focused session's agents as
Markdown through imscribe, behind the same gutter bar every agent text has, with that
decision's option buttons, a free-text box, and "N more waiting". Its pure half is
`pptmstr/ui/question_card.py`'s `card(snapshot, session, pinned)`; its draw reuses
`decision_view.draw_answer_box`, so the answer is the `DecisionAnswered` intent the inbox row
already sends and reaches the asker through `read_decisions` byte for byte as today. A
`raise_decision` takes `question`, a Markdown `body` and `standing`; everything else is
optional, and a decision raised in the old shape still draws. Decision bodies, then the
commands, digest and write-request bodies still drawn as raw `text_colored`, go through
`widgets.author_document`, which already exists, already draws the bar outside the view, and is
how the board and DETAIL's link threads are drawn today. `raw text_colored` stays as the
fallback. A held wake or a waiting approval is one line above the card, built from
`Snapshot.needs_you` and not from `read_pending`.

---

# Part 0 — The feedback checked against the tree

Each "cause" in the feedback was read by the coordinator and not run. Checked here by reading;
none was reproduced in a window.

| § | The feedback says | Verdict | Where (read) |
|---|---|---|---|
| 12 | The composer's state line varies from one to three wrapped lines, so the box below it moves | **Right at `HEAD`.** The mid-turn variant is one 40-word sentence under `push_text_wrap_pos`. `said_why`, which the feedback marked "not checked", **does** vary too: it is `text_colored(came_back)` with no clip, and `came_back` holds one line per message given back. | `git show HEAD:pptmstr/ui/compose.py`, `draw_conversation` and `said_why` |
| 12 | "around line 296–342" | Right for `HEAD`. The working tree is already different: the `composer` builder has moved the variants into `state_line` with `STATE_LINE_MAX = 64` and an ellipsis. That is that task's work in flight, not a defect of `HEAD`. | `git diff pptmstr/ui/compose.py` |
| 13 | A NOTICE run is `Hosted(literal, Kind.LITERAL)` around line 570 | **Right in effect, wrong in site.** `Hosted(…, LITERAL)` is `_hosted`, which is for tool runs. A NOTICE falls through `_closed`'s last branch and becomes `Part(run.literal, Kind.LITERAL, colour=…)`. Same result: never broken. The log's `_draw_typeset` opens with `horizontal_scrollbar` for it, as the feedback says. | `transcript_pane._closed`, `_hosted`, `_draw_typeset` |
| 13 | WRAP mode uses `text_wrapped`, "probably already right" | Right by reading: both WRAP branches call `imgui.text_wrapped`. Not run. | `transcript_pane` around the `RenderMode.WRAP` draw |
| 13 | Audit every other `Kind.LITERAL` use in the log | Only `_closed`'s last branch (NOTICE, COMPACTION) and `_hosted` (tool blocks) in the log. **A third source the feedback did not see:** `typeset.prose_parts` returns `Kind.LITERAL` for an indented paragraph no list accounts for, so an *agent's body* in any new surface overruns the same way. Part 2 closes it. | `parts.prose_parts` |
| 19 | A wake to a gated session was "held until its turn ends (parked at its gate)" for 8 h 45 m | **Right, and the hold is not a thing to surface separately.** The words are `channels.text._STATE_SAID[AWAITING_APPROVAL]`: the target is parked on an approval. That approval is already an `ApprovalNeeded` row in `Snapshot.needs_you` and in the status bar's "N need you · oldest …". What was missing is a line that says *which kinds* wait and for how long, where the operator is already looking. | `channels/text.py`, `app._status_bar` |
| 19 | The "link wake-limit hold" | It is `model.WakeChainHeld`, a row in `needs_you` (the link woke its leads `PEER_WAKE_CHAIN` = 6 times in a row without the operator acting), with a release action in the inbox. Already surfaced in NEEDS YOU; not in SESSION. | `model.WakeChainHeld`, `inbox._expand_wake_chain` |
| 22 | `widgets.author` is at line 1381 and draws with `imgui.text_colored` | Right. | `widgets.author` |
| 22 | The same path draws "about 16 other bodies: board results, task specs, notes, the digest, link threads and write requests" | **Half wrong.** The board's bodies and DETAIL's link threads are already typeset when their pane's switch is on: `board_pane._authored` and `detail._ThreadQuote.text` both call `widgets.author_document` and fall back to `author` only when `typeset.enabled(pane)` is false or the parts are none. Still raw-only: **decisions** (`decision_view._authored`, the closed list's answer, the unsent draft), **commands** (three `board_pane.author` calls in `command_view`), the **digest's** `Tone.AUTHOR` rows (`digest_pane`), and the inbox's **write-request** requester text (`inbox.write_request`). | `board_pane._authored`, `detail._ThreadQuote`, `command_view._writes`/`_reviews`/`_authored`, `digest_pane.draw`, `inbox.write_request` |
| 22 | A heading per section such as "option 1 of 3, as the coordinator words it:" | Right: `decision_view._options` and `sections`. Thirteen headings for a decision with three options and no undo. | `decision_view.sections` |
| 22 | Text "can't be selected or copied, and links aren't live" | Right for the raw path (ImGui text). The open row has no copy control; the closed list has `COPY` and `copy_all`. | `decision_view.draw_row`, `draw_closed` |
| 23 | `request_command`'s `writes` limits "aren't stated up front" | **Not so in this tree.** The tool's `writes` description names both limits (`MAX_WRITE_ENVIRONMENT_CHARS`, `MAX_WRITE_TARGET_CHARS` = 100). The refusals the coordinator met came from a schema older than the source: the feedback's own §11 finding that a resumed conversation keeps the tool schema it first loaded. | `commandbus` (the `writes` property) |
| 23 | `send_to_peer` "refused twice" for `subject` and `body` | **Right.** `subject` and `body` carry no description and no limit in the schema, and `_stated_peer_message` returns at the first problem. | `bus.SEND_TO_PEER`, `_stated_peer_message` |
| 23 | One refusal per round trip | **Right for `raise_decision` too**: every check in the handler is an early `return`. | `bus.raise_decision` |
| 24.1 | The going-ahead skill reads as overriding "ask in your reply" | **Right.** The skill says what only the operator can do "is asked at once — `request_command` … or `raise_decision` … — and never left as a sentence in a file". The unattended paragraph of the role text says anything else, new behaviour above all, "is asked at once with `raise_decision`", and the sentence before it says "ask in your reply". Two sentences, one after the other, point two ways. | `SKILL.md`; `templates.py` unattended paragraph |
| 24.2 | Six required fields turn a question into a form | **Right.** `situation`, `question`, `standing`, `options`, `sources`, `if_unanswered`. Four of them were made required by the 2026-11-30 record's R1–R3, for a good reason (context for an absent reader). The reason stands; the mechanism did not deliver it. | `bus.RAISE_DECISION` |
| 24.6 | Role text describes `read_digest` as the report to the operator, including "what is waiting on them", "with some parts passed on in full" | **Half right.** The template does say that and says to pass UNVERIFIED and INCIDENTS on in full. But the digest's own waiting section is a count by kind and says "What each is about is the operator's to read and is not shown here". So the digest never carried question text; the re-listing came from the agent's own memory of what it had asked. | `templates.py` (the `read_digest` bullet), `board/digesttext._waiting_heading` |

Three of these change the task text, and the board is amended through concerns (Part 7): `body`
needs five more files than it lists, `banner` must not read `pending.py`, and `authors` is
two groups short of the four it names.

---

# Part 1 — The question card

## 1.1 Where it lives

In `SESSION`, the dock that holds the log and the composer (`app.session_pane`), **between the
`##scrollback` child and `compose.draw_conversation`**, so it is not a child of anything that
scrolls and not drawn by the transcript pane. A wake, a notice or a report is a run in the log
(`SegmentKind.NOTICE`, `OUTPUT`); none can move a window the log does not draw. `CONTEXT` is the
same transcript pane without a composer, and gets no card: there is nowhere to type, and NEEDS
YOU is a dock of the same layout.

The card is drawn for `state.focus.node(snapshot)`'s **session**, whether the node is the lead
or a sub-agent (the composer refuses a sub-agent; a question from one is still the session's).
`session_pane` already computes it as `session = (node[0], None)`.

`composer_room` is measured after `draw_conversation` (`below - avail`), so a card drawn before
it is inside that measurement. It is measured a frame late (`_scrollback_height`'s docstring),
so the card appearing costs one frame of a short scrollback, as a composer taller than the last
frame's does today.

## 1.2 What feeds it

**Pure, in `pptmstr/ui/question_card.py`**, above the draw, as `decision_view.py` and
`compose.state_line` are laid out (STYLE §1):

```python
card(snap: Snapshot, session_id: str, pinned: DecisionId | None) -> Card | None
```

- **The set:** the `DecisionOwed` entries of `snap.needs_you` whose `decision.session_id` is the
  session. That is the lead's and every sub-agent's of the session. `Decision.is_open` is what
  makes an entry in `needs_you` (`store/owing.py`), so closed, answered, dismissed and withdrawn
  decisions are excluded by construction, not by a second filter.
- **Which one: the oldest by `(raised_at, id)`**, and **sticky**. `CardState.pinned` holds the
  id the card showed last frame; while that decision is still open it is the card, whatever
  else has arrived or been restored. Newest-first would put a question the operator is reading
  behind one that just arrived, which is the thing the operator asked not to happen. Sticky
  also guards a case this record did not establish: a resumed session restores its decisions
  with times mapped from the log (`store/restore.py`, `at_of`), and whether those sort before or
  after a live one raised since was not read to the end. If they can sort before, resuming a
  session could displace the card mid-answer, and the pin is what stops it. The `card` task
  checks the ordering and tests the answer either way.
- **The count:** `queued = len(set) - 1`, drawn "N more waiting". Not their text: the operator
  sees one question at a time.
- **Not here:** another session's decisions. A decision raised on a channel by session A's lead
  is session A's card, with `decision_view.channel_facts` saying who else reads the answer; the
  lead of session B reads it by `read_decisions` and is woken by it (`store.decisions._decided`),
  and gets no card, since it did not ask. What is waiting in sessions other than the focused one
  is the banner's line (Part 6).
- **A withdrawn question with an unsent draft** is not dropped without a word. Its asker took
  it back, which the operator did not choose, so `_keeps_draft` keeps the draft
  (`DecisionState.attend`). The card shows that one decision as withdrawn with the draft, a copy
  and a discard (`decision_view._unsent`'s controls), until the operator lets it go.

The result, `Card`, holds the `DecisionOwed`, the count behind it, the asker's role
(`decision_view.asker_role`), the facts line, the option labels, and nothing the draw has to
decide.

## 1.3 What it shows

Top to bottom, at a height that does not change while a card is showing (Part 1.6):

1. **A line of pptmstr's own**: "question from {role} · {age} · {N more waiting}", plus
   `decision_view.channel_marker` when there is one, and `fate_line` in the warning colour when
   the asker has stopped (an answer to it may never be read; dismiss is the way out).
2. **The question, then the body**, behind the bar. `question` is one line, as the headline of
   the document; the body is Markdown (Part 2). This is the only agent text on the card. It is in
   a child of its own that scrolls inside the card, vertically and sideways, so nothing the
   agent wrote can move the log or the pane.
3. **A facts line of pptmstr's own, compact**: the standing ("asks you to decide" / "already done:
   asks you to ratify"), reversibility (`reversible_said`), what it blocks
   (`decision_view.blocks_text`), what happens if unanswered when stated, and the count of
   sources. Omitted parts are omitted, not drawn as "(not stated)" boilerplate.
4. **One button per option label** (Part 5), then the answer box and `send answer… / dismiss…`.
5. **One line**: "a message typed in the box below goes to the session and does not answer this".
   The composer is a second text box a few pixels under the card, and an answer typed there is
   a prompt that resolves nothing.

## 1.4 How it is answered

**One path, the one in use today. No second intent is added.**

```
card or inbox row: decision_view.draw_answer_box
  -> bridge.emit(DecisionAnswered(decision_id, answer=draft))        node_id None: the operator's
  -> store._apply, DecisionAnswered arm  (store/__init__.py)
       -> store.decisions._ended_by_operator   refuses an over-long answer (MAX_ANSWER_CHARS),
                                                an ended decision, any intent naming a node
       -> model.Answered(text=answer, at=…)    stored byte for byte
       -> store.decisions._decided             SessionWoken for the asker's session and, on a
                                                channel, the other lead (waketext names the id)
  -> asker calls read_decisions(decision_id)
  -> bus.read_decisions -> DecisionsRead intent -> DecisionsDelivered effect
  -> decisiontext._decisions_text -> _decision_whole -> _answer_lines   "> " + each line, whole
```

An **option button fills the box with that option's label and arms the second press**; it does
not send. The decision module's own record says an answer is final and sent as typed, in two
presses (the module docstring of `decision_view`); one press would make it the one irreversible
act in the pane that takes a single click. The box then holds exactly the label, so what
`read_decisions` hands the asker is `> Keep it`, the same bytes as typing "Keep it". A draft
the operator already typed is not overwritten: the option buttons are greyed with a tooltip
"clear the box to pick one".

**A hazard in the shared state, found by reading `DecisionState.attend`.** The inbox calls
`attend(snap, focus, …, focused=<the row under its cursor>)` every frame it is drawn, and it
sets `confirming = None` when the confirming decision "is not the focused one". The card's
armed second press is a `DecisionState.confirming` of a decision the inbox cursor is not on, so
the inbox would disarm it every frame and the card's confirm button would never survive to a
click. `confirming` is therefore **per surface** (`dict[Surface, tuple[DecisionId, Act]]`,
`Surface` an enum of `ROW`, `DETAIL`, `CARD`); `attend` takes its surface and clears only its
own. Drafts stay per decision, shared by every surface, because that is what the store finishes
with (`_keeps_draft`). A test arms the card, runs the inbox's `attend`, and asserts the card is
still armed. (The `card` task owns this edit to `decision_view.py`.)

## 1.5 How it meets everything else

| | |
|---|---|
| `raise_decision` | The raise is what puts a `DecisionOwed` in `needs_you`; the card is a view of it, so there is no new store state and no intent. `MAX_OPEN_DECISIONS_PER_ASKER = 8` still bounds the queue. |
| `read_decisions` | Unchanged. The card is where the answer is typed; the asker's read is where it is handed over. `first_delivered_at` and the "answer not yet read" lines are untouched. |
| The digest | The agent-facing digest already says only the count and kinds of what waits (`digesttext._waiting_heading`). The operator-facing `digest_pane` keeps its "WAITING ON YOU" lines. **What changes is what a lead is told to do with them** (Part 7, `guidance`): a question waiting on the operator is on the card, so a report names no question's text. |
| Wakes, notices, reports | Out of the log's child, so none can move the card. The answer's wake still lands in the log as a NOTICE to the asker's lead, as today. |
| A worker's decision versus the lead's | One card, either asker. The facts line says the role. A sub-agent is not woken by the answer; its lead is, with the message that says to pass it on (`waketext._relayed`), and `decision_view.fate_clause` already words that for the confirm step. |
| A decision on a channel | Raised by a lead only, parked first at the gate like `send_to_peer` (so it first appears as an `ApprovalNeeded` whose block is `gate.rows.raised_decision` — Part 5 amends it). Once it is a decision, it is the card of the asker's session with the channel line. |
| NEEDS YOU and DETAIL | Still list and open every decision. The card is a place to answer the *one*; the rows are the place to find the rest. Both draw the same body through the same function. |
| Dismiss | Kept. A question whose asker has stopped would otherwise pin forever. It takes two presses, as today. |

## 1.6 Stability

The card's height is a function of the font and of `CARD_BODY_LINES`, not of the question. The
body child is that many lines whatever it holds (it scrolls past), the answer box is
`_ANSWER_BOX_HEIGHT`, the option row is one line even with no options (an empty row, so the box
below does not move when the next question has options and this one had none). Answering a
question and showing the next one is then no change of height. The card appearing for the first
question and leaving after the last move the composer **once each**, which is the operator's
answer to "a question arrived" and "no more", not a bounce.

**Not offered: collapsing the card.** "Pinned until answered" is the requirement; a collapse
triangle is the way back to a buried question.

---

# Part 2 — An agent's Markdown body becomes an imscribe view

## 2.1 What exists (read)

`typeset.document(cache, key, parts, *, height_cap, …)` draws a tuple of `Part`s under a key.
`widgets.author_document(views, key, parts, *, height_cap)` is that call inside the gutter
and the bar. The board's `_authored` and DETAIL's `_ThreadQuote.text` already do it, and
`typeset.prose_parts(text)` is "the one rule for whether a body is markdown" every body goes
through. So **nothing new is needed to draw a Markdown body behind the bar**; the decision
surfaces and three other callers have not been moved onto it.

## 2.2 Cost per frame, and what is cached where

The task asked for a cache "by (text, width, theme)". The library's view already holds that
internally, so the pane's job is smaller. `views._draw` (read):

- compares the parts **by identity** when the same tuple is handed again (`entry.token is
  parts`), and part by part only when it is not;
- lays out again only when the measure (width) changes, and inks again only when the theme
  object changes (`entry.inked is ui_theme.current()`);
- draws what is on screen, culled.

So a frame with an unchanged decision costs one draw of the visible blocks. **What the caller
owes is the tuple's identity and the key.** A decision's `body` never changes after it is
raised (`Decision` is frozen and nothing edits a text), so its parts are built **once per
decision id** and held beside the view, as `board_pane._body_parts` holds a body's. The key
names what is shown: `(decision.id, "body")`. A frame never calls `prose_parts` on a decision it
has already built.

**One `ViewCache` per pane, never shared** (the package docstring's rule). A pane here is the
dock whose switch `typeset.enabled(...)` reads:

| Surface | Pane switch | Cache |
|---|---|---|
| inbox row | `Pane.INBOX` | one held by `decision_view` for the inbox, keyed by decision id |
| DETAIL | `Pane.DETAIL` | one held by `decision_view` for DETAIL |
| the card, in `SESSION` | `Pane.CONTEXT` | one held by `question_card`'s state; **not** the log's: the log prunes its cache by the keys it drew (`ViewCache.prune`) and would drop the card's |

Held at module level in `decision_view`, keyed by `typeset.Pane`, as `inbox._VIEWS` already is
"because `draw` is handed no presentation-state object of this pane's own". That keeps
`inbox.draw_row`'s and `detail`'s call signatures as they are. Pruned from
`DecisionState.attend` by the decisions the snapshot still holds. `views._draw` says "drawn
twice in one frame" if one key is drawn twice with one cache, so the card's key and the row's
cannot meet: they are in different caches.

`typeset.enabled(pane)` is asked **every frame** where the body is drawn, and the raw path is
taken when it is false (Part 4). A library that stops mid-frame tells the gate
(`gate.stopped`) and `enabled()` is false from the next frame, so a pane that asks each frame
changes branch with no other change.

## 2.3 Selection, copy, links

A run of consecutive Markdown parts is **one view with one selection**, copied with Ctrl+C
(`views` near `copy_as`); a part ImGui draws (a literal or wrapped part) is not part of it. A
decision body is Markdown, so the whole of it is selectable and copied as one.

**Links are live** and a click goes to `links.follow`, which opens only `http`, `https` and
`mailto` with no user before the host, and says why in a tooltip when it refuses
([`archive/2026-10-20-…`](archive/2026-10-20-an-address-in-a-reply-opens-in-its-handler.md)).
That policy is the app's and is already installed (`typeset.follow_links`). **This record adds
none and removes none.** What it does add is a body an agent writes with a link in it, which the
transcript already has: an agent's own reply is the log.

## 2.4 What is missing

**In `ui/typeset/parts.py` (pptmstr's, not imscribe's):** a way to say "this is an agent's
document, never sideways". `prose_parts` returns `Kind.LITERAL` for an indented paragraph, and
`LITERAL` is "never broken" (Part 0, §13). The decision surfaces need
`prose_parts(text, wrapped=True)`, which returns such a paragraph as `Kind.WRAPPED_EXACT`
(every character, broken at the edge) and sets `demote` (Part 3). It is a pure function with
a unit test. `decview` adds it; it is not in `decview`'s listed files and the task is amended
(Part 7).

**In imscribe 0.2.0:** one thing; see Part 8.

---

# Part 3 — The gutter bar is kept

`widgets.author`'s reason for being (its docstring): a line of an agent's text is otherwise a
line of the pane, and a result can spell a row headline, a standing line or a heading as
exactly as the pane does. So the difference is **not left to the words**: the text is indented
by a gutter and the bar is drawn in it, where no character of the text can land. A line
without the bar is the pane speaking.

## 3.1 The rule the typeset path keeps

1. **The bar is drawn by pptmstr, outside the view.** `author_document` indents, draws the
   document, unindents, and then draws a line on the draw list from the document's top to its
   foot at an x inside the gutter. The library never draws the bar and never sees the gutter.
2. **Every agent document goes through `author_document`, and nothing else calls
   `typeset.document` or `typeset.markdown` on agent text.** A function a pane could call
   without the bar is the thing the bar exists to make impossible.
3. **The agent chooses no ink, face, size or role.** The parts of an agent document are built
   by one function (`prose_parts(text, wrapped=True)` above): `colour=None` (so the library's
   palette roles apply, never a pane's named role), `role` default, no `Hosted` part (that is
   the log's tool blocks and is drawn by a host pptmstr wrote), and `demote` high enough that a
   `#` in a body cannot outrank a heading of the pane's own (`Part.demote`: at 1 an h1 is set as
   an h2, and past the third level a heading is body-sized bold; `brief_pane` demotes by
   `_ENTRY_LEVEL` = 2 under a heading it sets itself, and an agent body gets the same 2, so its
   h1 is a third-level heading and every lower one is bold body text).
4. **The document is bounded.** A card's body is a child of fixed height; a row's is capped
   (`height_cap`), as the board's is; both say a cut text was cut on a line of the pane's own,
   outside the bar (`board_pane.clipped_parts`'s note is a `Part` *inside* the document, in the
   dim ink; for a decision the note is a pptmstr line under the bar, as `_authored` has it).
5. **Text is made drawable first** (`widgets.author_text`; STYLE §3 on lone surrogates and NULs):
   `thread_body_parts` shows the shape.

## 3.2 What an agent can still do inside the bar, and why that is not chrome

- **Headings, bold, lists, tables, code, quotes, rules, links.** The library's block kinds are
  `PARAGRAPH`, `HEADING_1`–`6`, `BULLET_ITEM`, `ORDERED_ITEM`, `QUOTE`, `CODE`, `RULE`, `TABLE`
  (**run**: `imscribe.BlockKind` on 0.2.0): **no image block**. So a body cannot draw a
  button-shaped picture; a link is drawn in the link ink and underlined, and a click opens an
  allow-listed address and cannot reach pptmstr's state.
- **A figure.** A ` ```mermaid ` or ` ```math ` fence is drawn as a figure or formula once the
  document has settled (`figure_host`). That is pixels, never a widget, and inside the bar. It is
  the same as in the transcript. `figures/` and its sanitiser are not touched by this work.
- **The ink of the bar** is `P.accent`, which is also the library's heading and link ink
  (`themes.build_palette`). The bar's *position*, not its colour, is the signal, and the first
  rule above is why: it is drawn every time and in the gutter, and no text is.

## 3.3 How it is tested

These go in `tests/test_author_typeset.py` (`decview`), after the shape of
`tests/test_board_pane.py`'s `author` test (a faked `imgui`, the draw list spied):

- **The bar is drawn, in the gutter, top to foot, with the document.** `author_document` over
  non-empty parts: `indent` then `unindent` by the same positive gutter, exactly one `add_line`,
  `x0 == x1`, `left < x0 < left + gutter`, `y0` the cursor at the top, `y1` the foot.
- **No parts, no bar** (the existing contract), and the caller then draws the raw text through
  `author`, which has its bar.
- **Hostile text builds only safe parts.** For a body holding `# H`, an indented paragraph, a
  fence, a table, a `\u0000`, a lone surrogate and 50,000 characters on one line: every part is
  `MARKDOWN` or `WRAPPED_EXACT`; none is `Hosted`, none has a `colour` or a non-default `role`;
  every `demote` is at least two; no text contains NUL or a surrogate.
- **Nothing draws agent text without the bar.** A source-reading test, in the family of
  `test_verbatim_drawn`'s read of `pptmstr/ui`, asserts `typeset.document(` and
  `typeset.markdown(` appear in `pptmstr/ui` only in `widgets.author_document`, `typeset/`
  itself and the transcript's and brief's own surfaces, each named.
- **The same under `IMSCRIBE_NO_TYPESET=1`**, which `make test IMSCRIBE_NO_TYPESET=1` runs: the
  suite's bar test must pass with the library unavailable, since it fakes `imgui`.

Per STYLE §2, each is **mutation-tested against the current line**: delete `add_line`, take
`indent` out, let `prose_parts` return `LITERAL`, and the named test fails.

---

# Part 4 — The `IMSCRIBE_NO_TYPESET` fallback

**Decided: the raw `widgets.author` path stays as the fallback, unchanged.**

- It is the path every pane already takes when `typeset.enabled(pane)` is false, whether from
  `IMSCRIBE_NO_TYPESET`, the operator's switch, a pane switched off, the library absent, or the
  library stopping mid-run (`gate.stopped`). That last case happens **during a frame**, so a
  fallback that drew less than everything would be a decision that vanished at the moment the
  library broke. The task's own must-not-break is that "the no-typeset path still draws
  everything".
- Markdown shown raw is readable: a `-` list is a list, `**` is noise. The structure the
  decision body adds (a list with a bold label) degrades to what a person would have typed.
- A second, pptmstr-written Markdown reader for the fallback would be a renderer to keep right
  beside the one the library is, for a path run by nobody until the library fails.
- **The card's controls do not depend on it.** Option buttons come from the structured
  `options` (Part 5), not from reading the body, so the card works the same in both paths.

Its cost, said plainly: on the fallback the operator reads raw Markdown in a bar. Decision
surfaces add the test that they draw every character with the library unavailable (`decview`).

---

# Part 5 — `raise_decision`'s new shape

## 5.1 The schema

| Field | Now | After |
|---|---|---|
| `question` | required, ≤ 1,000 | **required, one line, ≤ 300** in the new shape. It is the card's heading and every list's line (`decisiontext._MAX_QUESTION_LINE_CHARS`, `fleetsearch`, `pendingtext`). |
| `body` | — | **required in the new shape**, Markdown, ≤ 4,000: what is going on in the operator's terms, each option with what choosing it changes, and the recommendation. |
| `standing` | required | **stays required.** A default of `operators` would say "nobody has decided" of work that was already done: STYLE §3's "a default where the honest answer is a refusal". |
| `options` | required, 2–4 of `{choice, consequence}` | **optional**: 2–4 button **labels**, each a string ≤ 80. Consequences are in the body. The old object form is still accepted. |
| `if_unanswered`, `blocks`, `reversible`, `undo`, `sources`, `channel` | `if_unanswered`, `sources` required | **all optional.** Shown compactly (Part 1.3). |
| `situation`, `evidence`, `recommendation` | situation required | **not in the new schema**; still accepted from a session holding the old one (below). |

**The two shapes are exclusive.** A call with `body` is the new shape and is refused if it also
carries `situation`, `evidence` or `recommendation`; a call without `body` is the old shape and
keeps today's required fields. One mixed shape would make the read-by-id size bound a sum of
both, which it does not afford (5.4).

**Why the old shape stays accepted.** A resumed conversation keeps the tool schema it first
loaded, and the server accepts keys the schema does not declare (the feedback's "After the restart" notes: "the schema has no
`additionalProperties: false`, and the server accepted the key"). Every session open across the
deploy sends the old shape for the rest of its life. A handler that refused it would turn the
fix into a night of refusals.

**Refusals report everything at once** (§23, folded in): the handler validates every field,
collects each problem as a sentence naming its field and limit, and returns them in one reply
under the existing `The decision was NOT raised.` first words (`runmetrics.RAISE_REFUSED` pins
that prefix and `_RAISE_FIELDS` pins the field names, so `body` joins that set in `runmetrics`).
The few checks that need the store (sources, the channel, the id's uniqueness) stay after the
shape checks; a shape error is reported with every other shape error, not one at a time.

## 5.2 The record: one additive field, and why not none

The task asked for a migration **without a store change if possible**. It is not possible
cleanly, and the smallest change is one additive field.

The no-change route is to put the body in `Decision.situation` and leave `options`, `sources`
and the rest as the new call states them. It fails on `Decision.predates`: a decision "raised
before the field existed" is the one with `situation == ""`, `options == ()` or
`sources is None`, and `predates_line` and every surface say `RAISED_BEFORE_THE_FIELD` under
each. A **new-shape** decision with no `options` and no `sources`, both now optional, would be
labelled "raised before this field existed", which is false, and a record cannot say otherwise
because the three stored values are the same.

So `Decision` gains `body: str = ""`, and `predates` returns `()` when `body` is non-empty. The
record that carries it (`boardlog.Raised`) gains `body: str = ""` the way `undo` and `situation`
were added: a key a build older than it ignores, and a record with no key reads as `""`. The
new text needs nothing to be made drawable: `drawable.undrawable` and `drawable.shown` walk a
record's dataclass fields, so a field added to `Decision` is covered by default, and only
`DecisionAnswered.answer` is in `store._VERBATIM` (STYLE §3). The
four places that copy the fields are `Raised`, `boardfacts` (writes it), `store/restore.py`
(reads it) and `decisiontext._decision_whole`'s two lists. **No store reducer arm changes**:
`DecisionRaised` files the record it is handed.

## 5.3 How an existing decision still renders

A stored decision has `body == ""` and takes the **old path**: `decision_view.sections` as it is,
with `predates` working as it does. Nothing is migrated and nothing is rewritten. Two changes
apply to it, because they are about the pane and not the shape:

- **No boilerplate headings.** "option 1 of 3, as the coordinator words it:" and "what choosing
  option 1 changes for you, as the coordinator states it:" are gone. The headings are
  short and in pptmstr's voice ("what is going on", "options", "if you do not answer",
  "the evidence", "its recommendation"), one each. The "as {role} tells it" suffix goes: the
  bar says whose words they are, and the card's heading line says the role once.
- **Options are one compact list:** the choice on a line, its consequence under it, built by a
  pure function from the two strings. It builds a Markdown list **from agent text**, so the
  function makes each choice one line (`board_pane.one_line`) and escapes Markdown
  punctuation in it, and `decview` carries a test with a hostile choice (`**`, a newline, a
  heading marker) that asserts it stays one list item. The headings stay outside the bar.

**Tests:** a decision in the old shape from the existing fixtures
(`tests/test_decision_restore.py`, `tests/test_decision_fields.py`), drawn under both renderers;
a restored log with no `body` key; a new-shape decision restored and drawn; and a new-shape
decision with no options and no sources, drawn **without** `RAISED_BEFORE_THE_FIELD`.

## 5.4 What else reads a decision's fields

Found by reading; each is a file the `body` task did not list:

| File | Reads | What changes |
|---|---|---|
| `gate/rows.py::raised_decision` | `situation`, `question`, `if_unanswered`, `options`, `sources` of a **parked** `raise_decision` (a channel raise parks at the gate) | A new-shape raise would be drawn "situation: refused/missing". It is a **pure presenter of arguments**, not the gate's policy, and the task's "do not touch the gate" is about policy; but the file sits under `gate/`, so this record **asks the lead to confirm** before `body` edits it (Part 7). |
| `templates.py` + `tests/test_templates.py` | `_raise_field_lines`, two `raise_decision(…)` spellings; `test_every_raise_decision_spelling_names_the_required_fields` and `test_the_raise_field_line_names_exactly_the_required_fields` pin them to `RAISE_DECISION.schema["required"]` | The moment `required` changes both go red. `body` makes the **spelling and the required list** accurate and leaves the wording to `guidance`. |
| `runmetrics.py` | `_RAISE_FIELDS`, pinned to the schema by `tests/test_runmetrics.py` | Gains `body`. |
| `fleetsearch.py` | a decision's `question`, `evidence`, `recommendation` | Searches `body` too. |
| `decisiontext.py` | `_decision_whole`, `_fields_laid`, `_FIELD_NAMES`, `_DECISION_FRAME_CHARS` | See below. |

**The size bound.** `read_decisions` returns one decision whole and the reply must fit
`replies._MAX_BOARD_CHARS = 30,000`; `tests/test_bus.py` builds the worst case from the
constants. Today's fixed sum is four texts × (3 × 1,000 + 2), the undo, the answer, eight ids and
the frame. The new shape's fixed texts are `question` and `if_unanswered`; **`body` is fitted, as
`situation`, `options` and `sources` already are** (`_fields_fitted`: cut at a line with a notice
when it does not fit, only reachable with a body of mostly line breaks). The operator's pane
draws the whole body (`DETAIL_CHARS` = 20,000). The `body` constant is
`MAX_DECISION_BODY_CHARS = 4_000`; the four texts it replaces were 4,000 characters in all.

## 5.5 What this reverses of the 2026-11-30 record

| R | Then | Now |
|---|---|---|
| R1 `situation` required | yes | folded into `body`, which is required |
| R2 `options` 2–4, with consequences, required | yes | optional **labels**; the consequences are in `body` |
| R3 `sources` required, `[]` a statement | yes | optional; still checked when given, and glossed in the body (R6 stands) |
| R4 `if_unanswered` drawn under the question | required | optional; one clause on the card's facts line |
| R5 `'taken'` + irreversible refused | yes | **kept** |
| R6, R7 glosses and sources open from the row | yes | **kept**: `fleet_find.draw_glosses(snap, body, key)` is handed the body text |
| R8 raised where the context lives | yes | **kept** |

The intent of R1–R3 (an absent reader needs the context) is kept. The mechanism was a form;
the operator's words say it produced a dozen fragments with no story. Making the context one
Markdown text and telling agents to write it for the operator (`guidance`) is the same intent
without the form.

---

# Part 6 — Approvals the operator will miss (§19)

## 6.1 What to surface, and from where

**From `Snapshot.needs_you`, not from `pending.py`.** The task text points at `read_pending`'s
facts. `pending.pending(snap, session, now)` is a lead's own view (its links, its commands, its
decisions), computed for the agent; the operator's projection is `needs_you`, which is one
tuple over every kind the operator owes (STYLE §1, "Derive; do not store") and already holds
`ApprovalNeeded`, `WakeChainHeld`, `PeerMailHeld`, `PeerQuestionUnanswered`, `CheckInDue` and
`CallAbandoned` for every session. The facts §19 names are all there: the held wake is a parked
approval (`ApprovalNeeded`, with `since`) or a `WakeChainHeld`.

One pure function, in `pptmstr/ui/attention_banner.py`:

```python
banner(snap: Snapshot, session_id: str | None, now: float) -> Banner | None
```

counting, **excluding the card's own question** (the card is that one): approvals, commands,
the other questions of *other* sessions, and the holds, each with the age of the oldest. One line,
in the operator's terms and in kinds, for example "3 approvals waiting (oldest 8h 45m),
1 link wake held, 2 questions in other sessions". Hidden when empty. A click opens NEEDS YOU
at the oldest. The wording is `banner`'s; it names no agent's text (`DecisionOwed.summary` is
composed from structure, `model.DecisionOwed`'s docstring, and is the only text the banner may
quote).

It is **one line above the card**, drawn by `session_pane`, and so is on screen whenever the
composer is. In a layout with no SESSION dock the status bar's "N need you · oldest …" remains
and the banner does not exist; stated, not fixed.

## 6.2 Design only: the overnight batch of approvals

**Not built, and not for this branch.** The idea is the feedback's §19 lesson written down so
it is not lost.

**What happened (relayed).** The operator left at ~23:25 having said everyone should keep
working. The coordinator had routed work through the steward, an attended gated session, and
asked for approval after the operator had gone. The steward parked on it, and mail to it waited
(8 h 45 m) because a wake to a session in an open turn is held until the turn ends. Nothing ran
overnight.

**What the tree already does (read).** The approval is a row, counted in the status bar and in
the new banner; the held wake is worded by `channels/text`. So after this branch the operator
who is *looking* sees it. Nobody was looking.

**Three designs, in rising cost:**

1. **Warn when the operator leaves.** A "these N will wait for you" notice when the window loses
   focus or the operator marks themselves away. Cheapest and the only one that needs no change
   to who may approve what. It needs a notion of "away", which pptmstr does not have (the
   operator can be away with the window focused).
2. **Ask for the approvals up front.** An agent whose plan needs approvals declares them ahead
   (a record of intended calls, named and bounded), the operator approves the batch once, while
   present, and each call is then matched against it at the gate. A new record kind and a gate
   matcher; every declared call must be *exactly* the call made (the gate already compares
   arguments for edited approvals, `gate.rows.is_edit`), or it parks as today.
3. **A charter of unattended step classes.** The operator names kinds of step the steward may
   take unattended (clone this repository, push a fast-forward to this branch). This is a
   policy change to the gate, and the most dangerous: an approval given before the calls exist
   is an approval of what an agent later chooses.

**Why none is built here.** Two and three are the gate's: "don't touch the gate" is this
branch's rule, and they need the operator's own decision on how much pre-approval is safe, which
is not an implementation question. The operator's feedback names the cheapest ("or the
operator's pane should warn 'these N rows will wait for you' when they leave"), and
`banner`'s one line is its on-screen half. **Open (operator's):** which of the three, if any.

---

# Part 7 — Sequencing, files, and corrections to the board

## 7.1 Order

```
plan ──┬─ wrap ───────────────────────────────────────────────┐
       ├─ composer ──────────────────────┐                    │
       └─ body ── decview ──┬── card ────┴── banner ── guidance ── gate
                            └── authors ──────────────────────┘
```

`wrap` and `composer` share nothing with the others (`transcript_pane.py`, `compose.py`) and
start now. `body` is the schema and the record; `decview` needs its `body` to draw; `card` needs
`decview`'s draw and the composer's stable layout; `authors` needs only `decview`'s function.
`guidance` waits for `card` and `body` so it describes what is built. One edit order to keep:
**`templates.py` and `bus.py` are edited in their own paragraphs** (the sibling session
`feat/easy-spinoff` edits the start-a-session paragraphs of both; `body` touches
`raise_decision`'s handler and tool block in `bus.py` and the raise-spelling lines in
`templates.py`, and `guidance` touches the description text and the role paragraphs).

## 7.2 Files per task, as the code needs them

The board's own `writes` are in the third column where this record disagrees.

| Task | Writes (this record) | The board lists | Why they differ |
|---|---|---|---|
| `wrap` | `ui/transcript_pane.py`, `tests/test_transcript_pane_wrap.py` | same | `_closed` (NOTICE, COMPACTION), not `_hosted` |
| `composer` | `ui/compose.py`, `tests/test_compose_state_line.py` | same | `inbox.py` also calls `said_why` (`_reply`), so `width` stays optional |
| `body` | `model.py` (`Decision.body`, `predates`, constants), `boardlog.py` (`Raised.body`), `boardfacts.py`, `store/restore.py`, `bus.py` (**`raise_decision` and `RAISE_DECISION` only**), `decisiontext.py`, `ui/decision_view.py` (`sections` dispatch only), `fleetsearch.py`, `runmetrics.py`, `templates.py` (the raise spelling and required-list lines only), `gate/rows.py` (**pending the lead's word**), tests: `test_decision_body.py`, `test_decision_fields.py`, `test_decision_restore.py`, `test_decisiontext.py`, `test_bus.py`, `test_templates.py`, `test_runmetrics.py` | `bus.py`, `decisiontext.py`, `ui/decision_view.py`, `tests/test_decision_body.py` | Part 5.4: each of the others reads a field the task removes from `required` |
| `decview` | `ui/widgets.py` (only if `author_document` needs a parameter), `ui/decision_view.py`, `ui/typeset/parts.py` (`prose_parts(wrapped=)`), `tests/test_author_typeset.py`, `tests/test_typeset_parts.py` | `widgets.py`, `decision_view.py`, `typeset/roles.py`, `test_author_typeset.py` | `roles.py` is **not needed**: decisions draw in `Pane.INBOX`, `Pane.DETAIL` and (the card) `Pane.CONTEXT`, all existing. `parts.py` is (Part 2.4). |
| `card` | `ui/question_card.py`, `ui/decision_view.py` (per-surface `confirming`), `app.py` (**one `session_pane` hunk and one `AppState` field**), `tests/test_question_card.py` | `question_card.py`, `compose.py`, `test_question_card.py` | the card is drawn from `session_pane` and not from `draw_conversation`, so `compose.py` is untouched; `app.py` is not on the list and must be |
| `authors` | two groups, not four: (a) `ui/command_view.py`, (b) `ui/digest_pane.py` + `ui/typeset/roles.py` (a `Pane.DIGEST` switch, `PANE_DOCKS`, settings), then `ui/inbox.py` (`write_request` only) | `board_pane.py`, `digest_pane.py`, `inbox.py`, `command_view.py` | the board and DETAIL's threads are already typeset (Part 0); `board_pane.py` is not a file to write, and the digest has no pane switch to ask |
| `banner` | `ui/attention_banner.py`, `app.py` (one hunk beside the card's), `tests/test_attention_banner.py` | `attention_banner.py`, `question_card.py`, `test_attention_banner.py` | it reads `needs_you` (6.1) and sits beside the card, not in its module |
| `guidance` | `plugins/pptmstr/skills/pptmstr-going-ahead/SKILL.md`, `templates.py` (the unattended paragraph, the `read_digest` bullet, the raise paragraphs; **not** the start-a-session ones), `bus.py` (the `RAISE_DECISION` description and `SEND_TO_PEER`'s property descriptions), `tests/test_guidance_text.py`, `tests/test_templates.py` | same, less `test_templates.py` | the template tests pin spelled text |
| `gate` | `notes/2026-12-03-operator-communication-manual-check.md` only | same | |

**`authors` and `digest_pane`**: the digest draws its rows as lines of mixed tone
(`Tone.AUTHOR` among `HEADING`, `ITEM`); the typeset form must join each **run of consecutive
`AUTHOR` rows into one document** and leave the others as they are, or a Markdown list split
across rows is a list of one-item lists.

**`wrap`'s "LITERAL means never broken" is also `decview`'s:** the `prose_parts(wrapped=True)`
function belongs to `decview` and is what `authors` calls.

## 7.3 Concerns to post (not amendments: they are for the agent that declared each)

- to **lead**, on `body`: the five extra files above, and `gate/rows.py` in particular.
- to **lead**, on `card`: `app.py` is a required file, `compose.py` is not.
- to **lead**, on `banner`: read `needs_you`, not `pending.py`.
- to **lead**, on `authors`: the board and the link thread are done; the digest needs a pane
  switch.
- to **lead**, on `decview`: `typeset/roles.py` is unneeded; `typeset/parts.py` is.

---

# Part 8 — For the imscribe lead (not changed here)

**Per-block horizontal scrolling for code and tables.** Today a fenced code block or a table
wider than the measure makes **the whole document** scroll sideways: `views._reach` asks where
the blocks that could run over were laid out and `_capped` hands its child
`WindowFlags_.horizontal_scrollbar`, and every other draw relies on the window the caller
opened (the log opens its own). A diff is the one block that scrolls its own rows
(`views._reach`: "a diff view scrolls its own rows"). §13's rule is that only code or a table
may scroll sideways and **inside its own block**. Until imscribe offers it, pptmstr's
mitigation is the card's own child (so sideways scrolling is bounded by the card, never the log
or the pane) and, for the log, the existing window scroll for tool blocks. **Read, not run**: no
oversized code block was drawn.

Nothing else is missing. Selection, links, wrapping, the missing image block and the theme's
inks are all as needed.

---

# Not doing, and open

**Not doing:** any change to imscribe, the gate, the sandbox, `figures/` or its sanitiser, or the
bus transport; building the overnight batch; a collapse control on the card; a second answer
intent or a one-press option; a cap lower than `MAX_OPEN_DECISIONS_PER_ASKER = 8` (the agent
guidance does the limiting, and a cap would turn into a refusal an agent retries).

**Settled by the builder, reversible, and recorded here so they are not re-asked:**

- the card shows only the focused session's questions, with other sessions' in the banner;
- `question` stays required and one line, `standing` stays required;
- option buttons fill the box and arm the second press; they never send;
- `Pane.DIGEST` is added for the digest's adoption, which puts one more checkbox in the
  settings dialog and one more key in `settings.typeset_panes` (**to check in `authors`**: that
  an unknown key in a settings file written by a newer build is tolerated by an older one).

**Open, and the operator's if they care:**

1. Which, if any, of the three overnight designs (6.2).
2. Whether a raise's reply should tell the agent how many questions of its session are already
   open ahead of it ("2 are open before this one"), so the agent learns to stop stacking. It is
   new agent-facing behaviour beyond the guidance text, and it is not planned here.

**Built by `decview`, and where it chose** (all reversible; read from the diff, not seen drawn):

- `widgets.author_parts(text)` is the one builder of an agent document's parts
  (`prose_parts(wrapped=True)` over `author_text`); `typeset.escape_markdown` is the escape
  (`AS_WRITTEN`, not a backslash, which the seam's reader sets as a backslash).
- A `Section` gains `markdown`, the same text as source where pptmstr wrote markup around the
  asker's words (the options' numbers). The clipboard and the raw path keep `text`, so the
  fallback never shows an escape mark. Glosses read the text as written.
- `decision_view` holds one `ViewCache` per pane and the parts per `(pane, decision, heading)`,
  pruned from `DecisionState.attend`. The inbox row (`Pane.INBOX`) and DETAIL (`Pane.DETAIL`)
  are typeset; **the closed list and an unsent draft stay on the raw path** and a list of ids
  (sources) is never markdown. `draw_body(pane=None)` is the raw path, so every earlier caller
  is unchanged.
- The rule above a decision's last section is drawn only for the older shape: it set the
  recommendation apart from the evidence, and a body decision has no recommendation of its own.
- The row's box gains `horizontal_scrollbar`: until imscribe scrolls a wide block inside itself
  (Part 8), the box is what a wide table scrolls inside.

**Built by `card`, and where it chose** (all reversible; read from the diff, not seen drawn):

- `ui/question_card.py` holds the pure half (`card`, `open_questions`, `answers`, `header`,
  `option_label`, `flow`) and the draw. The draw is `decision_view.draw_body` in a fixed-height
  child (`CARD_BODY_LINES`, vertical and sideways scroll) in `Pane.CONTEXT`'s switch, so the
  facts lines and every section are the row's and DETAIL's, not a second layout; the card adds
  its own header line, the option buttons, `draw_answer_box`, and the composer note. The facts
  are therefore inside the scrolling child and not a line of their own under it as 1.3 had
  them: one body, drawn once, is what keeps the three surfaces from wording a standing
  differently.
- `DecisionState.confirming` is `dict[Surface, ...]` with `Surface` = `ROW` and `CARD`. The plan
  names three (`ROW`, `DETAIL`, `CARD`); DETAIL is attended by the same `inbox.attend` call
  as the row (`detail.draw`), follows the same cursor, and so has always shared the row's armed
  press. Splitting it would need `inbox.py` to pass a surface through, and nothing is gained
  by it. `attend`, `arm`, `armed`, `disarm`, `pending` and `draw_answer_box` default to `ROW`.
- `AppState.question_card` is `CardState.pinned: dict[session_id, decision_id]`, per session
  so a pin on one session's question is not lost when the focus visits another.
- **Restored against live ordering, checked** (1.2): `store.restore.at_of` clamps a restored
  decision's time to strictly before the reading, so one restored sorts ahead of every
  decision raised after it, and a log time in the future cannot sort after one. A restore is
  withheld whole when the store holds a decision of the session the log lacks
  (`Unplaced.STORE_ONLY`), so a restore can only add an older question beside a live one when
  the log holds that live one too; then it sorts first and the pin is what keeps the live one.
  Both are tests.
- **Not built, against 1.2's last bullet:** a withdrawn question with an unsent draft is not on
  the card. The task's own list says withdrawn is excluded; the draft stays in
  `DecisionState.drafts` and DETAIL's closed list shows it with copy and discard
  (`decision_view._unsent`). The card hiding it is a draft the operator can still find, not a
  lost one; showing it on the card would give `card` a third input (the drafts) for the one case.
- An option button shows its words cut at `LABEL_CHARS`, with a tooltip of the whole; a choice
  that could not be sent as an answer (`sendable`) has no button. Buttons wrap by width
  (`flow`). The row is one line high when there are none.
- The card's height is not fixed during the second press: `draw_answer_box` puts one or two
  lines of what the press does above its button, and a hint line under a greyed send. That is
  the operator's own action in progress, and the box does not move for what arrives.

**Built by `banner`, and where it chose** (all reversible; read from the diff, not seen drawn):

- `ui/attention_banner.py`: `banner(snap, session_id, now)` reads `Snapshot.needs_you` (6.1) and
  returns the one line and the oldest row it counts; `draw` is a one-line `selectable` with a
  fixed id (`###attention-banner`), clipped with an ellipsis, the whole line and the click hint
  in a tooltip. A click is `focus.to_obligation(oldest)` then `_show_owed` (DETAIL in FOCUS),
  as a rail badge click does. `app.session_pane` draws it directly above the card.
- Each kind is "count, oldest age" ("3 approvals, oldest 8h45m · 1 link wake held, oldest
  5h00m"), listed held-for-the-operator first (approvals, wakes, mail, check-ins, commands,
  then other sessions' questions, peer questions, ended turns, failures, abandoned calls). Every
  `ObligationKind` has a name and a test holds it, so a new kind cannot be counted by the status
  bar and silently missing from the line. It quotes no agent text (a test).
- **Deviation from 6.1, which excluded only the card's question:** the focused session's own
  ended turn (`QuestionPending`) is excluded as well. Counted, every idle session the operator
  talks to carries a permanent "1 session waiting for a reply" under the composer that exists to
  answer it, which is the line the operator learns not to read. Another session's ended turn
  counts. The focused session's approvals and holds still count: neither the card nor the composer
  shows them.
- Hidden when empty, as 6.1 says; so it appears and leaves with one line of the composer's
  position each time, like the card. Not reserved: a permanent blank line would be the cost of
  never moving, and the operator's §12 complaint was the state line changing height every frame.
  The gate's manual check should look at whether one move per arrival is acceptable.
- `selectable` returns `(clicked, selected)`; a test that faked it as a bare bool hid a
  tuple-is-always-true click until the real-ImGui session-pane tests drew it. The mock now
  returns the tuple, and one test draws it in a real frame.
- The overnight batch (6.2) is unchanged and unbuilt.

**Built by `guidance`, and where it chose** (all reversible; read from the diff, not seen run by an agent):

- One paragraph, `templates._asking_lines` ("## Asking the operator"), follows the going-ahead
  paragraph in every lead's briefing, solo, requested and team. The going-ahead paragraph itself
  is unchanged, so "every session kind gets the identical going-ahead paragraph" still holds. A
  worker has no conversation to ask in and is told only `_raise_when_lines` (one at a time,
  nothing it can settle, ids kept to the evidence), in its raise paragraph beside the lead's.
- It narrows what is **asked**, never what the gate holds: "within the going-ahead rule" bounds
  "do not ask what you can settle", and the last sentence says a held call is the operator's to
  approve. The channel rule says what the card does only as built: a raised decision is pinned
  above the input with a count behind it; a question asked in a reply is the transcript's, so
  the asker keeps it in front of the operator with one line at the end of each reply. A raised
  one is not re-asked in replies, because the card keeps it.
- The unattended paragraph's "asked at once with `raise_decision`" gains "unless the operator is
  in the conversation" for `AUTONOMOUS` only, where the next paragraph already says the operator
  may write; a headless session has no such pane. This closes §24.1's two sentences pointing two
  ways without a second wording of the skill's rule.
- `read_digest`'s bullet no longer lists "what is waiting on them" as report content: the digest
  counts it and describes none, and the card holds the question. The banner (6.1) is not named
  in any agent text, because an agent cannot act on it.
- `SEND_TO_PEER`: `subject` and `body` carry their limits and an example (§23), and
  `_stated_peer_message` collects every problem in the arguments' own shape into one refusal.
  The marks and the write request are still read after, since they take `quiet` as stated.
  Follow-up, not done: a missing required field is refused by the server's schema check before
  the handler, one at a time, in words that do not name the field (the bus transport is not
  ours to touch), and `request_command`'s refusals in `commandbus` stop at the first problem.
- Tool descriptions: `RAISE_DECISION` says when it is the channel, one at a time, the operator's
  terms and an example with its limits; `tests/test_bus.py::_ANNOUNCED_DIGEST` was recomputed.
  The going-ahead skill gained one bullet and its length bound moved from 240 to 370 words.

**Not verified, and the gate must say so:** no oversized or hostile body was drawn in a real
window; the heights in Part 1.6 are not measured; the card, the banner and every typeset draw
have only the faked-`imgui` tests this record names. `gate`'s manual check is the first time
any of it is seen.

## 2027-01-01: the question leaves SESSION (decision dq-3dc3e9ed77a8)

This record's premise, "a question is never buried", assumed SESSION is the one pane the
operator watches, so the card was pinned there. The operator's words, when the card met
their layout:

> I _hate_ how a question is pinned _inside_ the "session" pane transcript. I usually run
> the "detail" pane along site the "session" anyway so it disrupts and causes duplicates.

They were asked to choose among a slim line in SESSION while DETAIL is open, detail pane
only, and a setting. The option as put: "The session pane never shows the card. Simplest,
but with the detail pane closed you'd only see a count (in the rail or banner) to tell you
a question is waiting." Their answer, verbatim: **"Detail pane only"**.

What replaced the card, as task `build` landed it (the plan is task `scope`'s result):

- `ui/question_card.py` is gone and SESSION draws no question. The question is read and
  answered in DETAIL, which draws the cursor's decision with the same `draw_answer_box`,
  `pick` and second-press send the card used; `Surface.CARD` is removed and the row's
  surface serves both.
- The pin is the cursor: DETAIL shows `focus.obligation`, which `FocusState.settle` keeps
  while it still resolves, so a restored older decision does not displace the question being
  read. `CardState` is gone. What it remembered per session while the cursor was on another
  session is not kept; a click on the line then opens the oldest open question, and drafts
  are per decision id, so nothing typed is lost.
- The attention banner's line leads with the focused session's open questions ("N questions
  open, oldest 4m12s: click to answer them in DETAIL") and a click points the cursor at the
  question and brings DETAIL forward. It shows with DETAIL open too: its height is reserved
  and it is a count, not a second drawing. No key reaches the question, so the line says
  "click"; a key would be new behaviour and is the operator's.
- DETAIL's body for a node that owes nothing itself (a pinned session node, or a departed
  command's spot) no longer says "nothing waiting on you from" while the session has an open
  question. It says "N questions open in" the session (named by its root node's task, not the
  cursor's node), counting every agent's as the banner does, and points at the banner line; with none open the words are unchanged. No control is
  added.
- Agent text no longer says the question is pinned above the operator's input. It says one
  question is in front of the operator at a time, with a count of those behind it, and that a
  report does not repeat it. `tests/test_bus.py::_ANNOUNCED_DIGEST` was recomputed for the
  `raise_decision` description, the `question` field and its refusal.

What this reverses: Part 1 (1.1 to 1.6), including "Not offered: collapsing the card"; Part
6's "excluding the card's own question" and the banner's deviation from it; and the guidance
lines that named the card. The rest of the note stands, and its history above is kept as
written.

The guidance of "Built by `guidance`" that a lead may ask in its reply and end it with an `Open with you:` line is
superseded by `2027-01-01-every-operator-question-is-a-decision.md` (decision dq-4c16d0cb7601):
every question to the operator goes through `raise_decision`. That section is left as written, as the
record of what was decided on 2026-12-03; the new note governs how leads ask.
