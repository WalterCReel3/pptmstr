# Fleet search answers "which session" from what the window shows, and not "where are we"

**Dated:** 2026-11-20 · **Status:** design; fs-1 built (`search(snap, query, now, wall)`), fs-2 and fs-3 not. Nothing here is decided by the operator
except what is quoted under "The operator's words"; every R is a builder's proposal and every O is
open. · **Found by:** step 1 of
[the mandate record](2026-10-21-a-coordinator-session-holds-a-mandate.md) ("Fleet search in the
UI") and its 2026-11-20 build plan row M2; "Not checked", first item: "Nobody has collected the
questions the operator actually asks." · **Evidence:** HEAD `a28f951`, with other tasks of this
round writing the tree. **Read**: `ui/projects.py` `roots`; `ui/session_menu.py` `card_title`,
`peer_label`; `ui/rail.py` and `ui/fleet_view.py` module docstrings; `ui/transcript_pane.py`
module docstring ("Find"); `model.py` `Snapshot` fields, `AgentRecord`, `Recalled`, `Task`;
`transcript.py` `Transcript`; `app.py` `_open_board_log`; `store/restore.py` module docstring;
[the pending record](2026-11-20-a-lead-reads-what-is-pending.md) R1 to R4;
`~/Documents/pptmstr-coordinator-retrospective-2026-11.md` §1, §3, §4.7, §4.8, §5, §8;
[the first dogfooding session](archive/2026-10-13-the-first-dogfooding-session.md).
**Relayed**: the operator's rulings `dq-9c155bbf34f9` and the open `dq-1f6de2ac836e`, from the
mandate record and this task's specification (a builder cannot open another session's
decisions); the retrospective's account of what the operator asked, which is the coordinator's.
Nothing was run.

## The operator's words

The questions collected are every one found in the records; there are four, and only two of them
are about finding.

| # | Words, verbatim | Where | Asked of |
|---|---|---|---|
| Q1 | "basically my "I don't remember which tab was doing this thing, you figure it out"" | mandate record, "The operator's words" | a hypothetical coordinator |
| Q2 | "where are we" | retrospective §4.7 [obs], as the coordinator wrote it: "The operator could ask "where are we" and get one ranked answer covering six sessions." | the run's coordinator |
| Q3 | "Where are we at with this?" | dogfooding record, the task typed into one session | that session |
| Q4 | "A truncated session display (short card title and project) is enough; details on hover." / "Every active session the operator can link is listed." | retrospective §8 U3, U2 [op] | the link form |

Two more are **inferred, not asked** (marked so they are not counted as collected):

- *Q5 — "which sessions direct this one?"* The retrospective's §3 row 12: two coordinators were
  live on the same leads and nobody noticed for an hour. The operator did not ask it; the run shows
  the cost of nobody asking.
- *Q6 — "what is waiting on me, oldest first?"* §8 U6's expected behaviour: "select the oldest
  first (for example the first command requested)". NEEDS YOU already answers it.

Q2's wording is relayed through the coordinator, and Q3 was typed as a task to an agent, so
neither is evidence of what the operator would type into a search box. That is the thinnest part
of this record, and O1 says what to do about it.

## What each question needs, and what the store holds

### Q1, "which tab was doing this thing"

The answer is "session X, task Y" (mandate record, "Two needs share the name"). The query is a few
words the operator remembers about the work: a repo, a feature, a PR number, a ticket id.

What the window shows for each, read from the store with no agent (**read**):

| Kind of session | Shown, and so searchable | Not in the store |
|---|---|---|
| Live, resumed in this process, or ran in this process and then closed | `card_title` (the task's first line), project (`cwd`), state; its board: task titles, specifications, results, notes; its decisions' questions; its commands' text and reason; its links, their charters and the mail the link thread draws | — |
| Recalled card: recalled at startup from its session file (`AgentRecord.recalled`) | `card_title`, project, `Recalled.last_message`, `created_at` and `last_active`, how it ended | its board, decisions, commands and mail. `_open_board_log` emits `BoardRestored` only when the pool takes a session, so a recalled card's board log is not read until it is resumed |
| Taken off the fleet (`Snapshot.off_fleet`) | nothing: `projects.roots` does not list it and no card is drawn | — (its records may still be in the store; see R2) |

**Run** (fs-1's tests in `tests/test_fleetsearch.py`): a card recalled at startup and never
resumed has no board in the store (`test_a_recalled_card_holds_no_board_and_is_reported_unsearched`);
a card that ran in this process and was then closed keeps its board and is searched
(`test_a_card_that_ran_here_and_was_closed_keeps_its_board_and_is_searched`, which closes it with
`AgentState.DONE`). The same holds for every other end
(`test_a_card_that_ran_here_keeps_its_board_whatever_it_ended_as`, parametrized over FAILED,
CANCELLED and RATE_LIMITED as well, with a sub-agent's end under the root;
`test_a_failed_card_closed_with_no_run_keeps_its_board` for `FailedSessionClosed`): the
reducer arms for these ends change the record and not the task map, so none of them drops a board. `AgentRemoved`, which nothing
emits, takes the record away and leaves its tasks; the session then has no root, so it is neither
searched nor reported unloaded (`test_a_removed_session_keeps_its_tasks_and_is_not_searched`). And `BoardRestored` is constructed only in
`app._open_board_log`, so no `fleetsync` path brings a board in
(`test_only_the_pools_take_brings_a_board_into_the_store`). The search reads "unloaded" from what
the store holds, not from `recalled` (`test_unloaded_is_read_from_the_store_and_not_from_recalled`).

So the store answers Q1 well for running sessions and weakly for recalled ones: a recalled session is
findable only by the words of its first task line and its last message. In the 2026-10-21 framing
("I don't remember which tab"), the tabs the operator has lost are most likely the long-idle ones,
and a recalled card is one of those. This is the gap that decides whether the agent version stays a
fallback, and it is not measured (O2).

### Q2, "where are we"

Not a search. The retrospective's answer was "one ranked answer covering six sessions", whose
"accuracy depended on" fresh reads (§3 row 1, §4.7). It was assembled from the coordinator's state
file and link mail, not the store (mandate record, "Against each step", 1). Its parts:

- **pptmstr-internal state:** each session's state, whose move each link is, what waits on the
  operator, open tasks. The rail, NEEDS YOU and each digest already draw all of it.
- **External state:** PR heads and merges, deploys, rulings verbatim (§4.8's state file). The store
  has none of it, by design (the pending record, "What it does not replace").
- **Ranking:** what matters most now. A judgement, and the one part of the answer the operator was
  asking for.

R1 below keeps Q2 out of the search.

### Q3, "Where are we at with this?"

One session's own question; `read_digest` and the digest pane answer it for that session. Nothing
fleet-wide is asked.

### Q4, picking a session to link

A filter over the same titles Q1 matches, at the scope of the link form. link-3 (who cannot be
linked, and why) and ui-2 / ui-2b (the short label) are on the board for U2 and U3; neither filters.

### Q5, Q6

Q5 is a lookup over `Snapshot.channels` by member, which the store holds for every link this
process has restored; it is shown today one link at a time (the card's channel line, the link
thread). Q6 is NEEDS YOU.

## Proposals (a builder's; not decided)

- **R1 — fleet search answers Q1, Q4 and Q5, and nothing else.** It returns hits, each naming a
  session and, when the hit is inside one, the task, decision, command or link. It does not rank
  sessions by importance, summarise, or say "where we are". Q2's internal half is already drawn;
  its external half and its ranking need an agent that reads fresh (§3 row 1), which is the
  coordinator's work and not this step's. Building a deterministic "where are we" would draw a
  second NEEDS YOU and still not have the part the operator asked for.
- **R2 — what it reads is what a pane draws, and the projection is defined that way.**
  - Sessions are `projects.roots(snap)`: off-fleet sessions are not searched, even though their
    records are in the store, because no card shows them.
  - A field is searched only where a pane draws it. The build checks each source in the R1 list
    against the pane that draws it and drops any with none; team concerns between agents are the
    one source here whose drawing this record did not check (see "Not checked").
  - A hidden sub-agent (`fleet_view.fold`) is not named in a hit, as the fleet view names it
    nowhere; a hit inside its root's board names the task.
  - **No disk.** A recalled card is searched on what its card shows. Reading its board log from
    disk to search it would make the search show what the window does not, which the property
    forbids. A recalled card's hit says "board not loaded: resume to search it". A card that ran in
    this process and was then closed keeps its board in the store and is searched like a live one
    (fs-1's tests; see the table under Q1).
- **R3 — no transcripts in the first build.** The transcript pane draws them, so the property
  allows it, but: the 2026-10-21 question "transcripts, or titles, boards and digests?" is still
  open (O3); a `Transcript` is a locked byte buffer per agent and tool output is most of it, so a
  fleet-wide scan per query is cost and noise the store fields do not carry; and the run answered
  Q2 without transcripts. The pane's own find (`Ctrl+F`, one session) stays the way in.
- **R4 — deterministic matching.** Case-folded substring match of every query word (all must
  match, in any field of one hit). Ranked by field (card title, then task title, then the rest),
  then by recency (`state_since` or `Recalled.last_active`, each converted on its own clock as
  `Recalled`'s docstring requires). Bounded: at most a fixed number of hits per session and in all,
  with "N more" said. Recomputed when the query or `Snapshot.seq` changes, not every frame.
- **R5 — choosing a hit is the operator's explicit act.** It moves the cursor to the session (and
  opens the board row when the hit is a task) through `FocusState.to_node`, as clicking a card
  does. It never moves the cursor on its own as results change, which is the focus record's rule
  for U5: selection changes only by explicit operator action.
- **R6 — the search is a UI projection, not a bus tool.** It is a pure function of the snapshot,
  `search(snap, query, now, wall)`, beside the other projections, and the window draws it. As
  built by fs-1 (`pptmstr/fleetsearch.py`), `now` is the store's monotonic clock and `wall` is the
  wall clock, which ranks recalled cards by `Recalled.last_active` without mixing clocks; it
  returns `Found(hits, more, more_total, unloaded)`, and fs-2 and fs-3 build against that. No agent runs
  it and no agent is offered it. An agent-facing fleet search would be a read of boards beyond an
  agent's links, which is exactly what `dq-1f6de2ac836e` has not ruled on; see O4.
- **R7 — the link form reuses it.** Q4's filter is R4's matcher over R2's sessions restricted to
  the link form's candidates, drawn with ui-2's short label. It is listed separately in the build
  plan because link-3, ui-2b and nl-1 write `ui/link_form.py` first.

## How it differs from `read_pending`

| | Fleet search | `read_pending` (pend-1, pend-2) |
|---|---|---|
| Reader | The operator, in the window | A lead, as a bus tool |
| Scope | Every session on the fleet, as the window shows it | The caller's own links, commands and decisions (pending record R4) |
| Question | "Which session was doing X?" | "What must I reconcile before I act?" |
| Input | Free text | None |
| Output | Hits naming a session and an item, ranked by field and recency | Five fixed sections, owed by and to the caller |
| Marks moved | None | None (pending record R1) |
| Depends on `dq-1f6de2ac836e` | No: the operator reads what the operator already sees | No: own scope only |

The two share one property, that reading changes nothing, and nothing else. A coordinator that
wants the fleet view does not get it from either: under `dq-9c155bbf34f9` it surveys its leads,
each reporting its own links (link-4) as the briefing tells it to (prop-1). The fleet search is
what lets the operator skip asking the coordinator; it is not a source the coordinator reads.

## Open

- **O1 — the questions are not yet collected.** Four found, two about finding, one relayed through
  an agent. Proposed: build R1 to R5, then count, over a run, how often the operator uses it and
  how often a query finds nothing. A count, not the query text: keeping what the operator typed is
  a record of the operator's words, which no record here has proposed keeping. Whether even a count
  may be kept, and where, is the operator's. Until then "well enough to make the agent version a fallback"
  (mandate step 1) is a hypothesis.
- **O2 — recalled cards.** R2 searches only what a recalled card shows (a card closed in this
  process keeps its board and is not affected; fs-1's tests). Showing a recalled session's
  board read-only (and so making it searchable) is a change to what the window shows, not to the
  search, and is not proposed here.
- **O3 — transcripts.** The 2026-10-21 open question stands. R3 leaves them out of the first build;
  adding them later changes cost, not the property.
- **O4 — an agent-facing fleet search.** Depends on `dq-1f6de2ac836e` (may a coordinator read
  boards and digests beyond its links), which is unanswered. Nothing in this record assumes either
  answer, and the build plan declares nothing that waits on it.
- **O5 — the key.** The transcript pane uses `Ctrl+F` for its own find. The fleet search needs a
  different binding, or the same one in TRIAGE only. The focus record's vim model (TRIAGE is
  movement) suggests `/` in TRIAGE. A builder's preference, not settled.

## Not checked

- Whether the operator's window draws team concerns between agents anywhere (the inbox pane draws
  operator obligations; task notes are drawn on board rows). R2 makes the build check it.
- Whether a resumed session's earlier transcript is in its `Transcript` or only the new run's. R3
  makes it moot for the first build.
- How large a fleet's store gets. The operator's "Message history shouldn't be large" (link record
  scope, relayed) is about links, not boards.

## Build plan

None waits on an operator ruling. Each row names exact files.

| Task | Writes | Waits on | Must not break |
|---|---|---|---|
| **fs-1** — the pure `search(snap, query, now, wall)` projection: R2's sources, R4's matching, ranking and bounds, the recalled-card "board not loaded" hit | `pptmstr/fleetsearch.py`, `tests/test_fleetsearch.py` | none | "It reads only the snapshot it is given, lists no session `projects.roots` leaves out, and names no hidden sub-agent." |
| **fs-2** — the find row over the rail and choosing a hit (R5, O5's binding as the builder picks it, recorded in the module docstring) | `pptmstr/ui/fleet_find.py`, `pptmstr/ui/rail.py`, `tests/test_fleet_find.py` | fs-1 (the focus record's change is built: its "Verified" line names `tests/test_focus.py`) | "The cursor moves only when the operator chooses a hit." |
| **fs-3** — the link form's filter (R7) | `pptmstr/ui/link_form.py`, `tests/test_link_form.py` | fs-1, link-3, ui-2b, nl-1 | "No session the form would list unfiltered is hidden by an empty query." |

**Not first:** the use count (O1) until the operator rules on keeping it; transcripts (O3); any
agent tool (O4).
