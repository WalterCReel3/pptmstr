# pptmstr delivers peer mail: one sweep for wakes, chasing, timers and stuck leads

**Dated:** 2026-12-11 · **Status:** design for the operator's approval; nothing is built · **Asked:**
the operator, "Should pptmstr be doing upkeep on peer message delivery. The subagent teams seem to
work pretty well." · **Basis:** read at 5ae9849, sizes in code lines · **Evidence:** feedback §28,
§31 (four silent holds in two days), §32; `2026-12-11-the-wake-bound.md`.

**The idea.** A sub-agent never wakes its parent: the harness delivers its completion. Peer mail
works the other way round. Each sender chooses a wake by choosing quiet or not, a bound that never
decays holds wakes until the operator acts, and a question nobody answers becomes a row for the
operator. Instead, pptmstr owns delivery. A sender chooses only what to say and whether it needs an
answer, and one periodic sweep, which has the clock and the snapshot, does the upkeep.

**The sweep.** One function in the shell's `begin_frame`, run every 30 s (not per frame), reading the
frame's snapshot and emitting one intent per action. The reducer marks each action, so it never
repeats. It replaces the per-feature ticks `_age_questions`, `_check_for_due_check_ins` and the
wait-wake check. Each pass it does four things:
1. **Deliver.** A running lead whose root is waiting for input, with unread mail on a link, is woken
   when the oldest unread is due: at once if not quiet (the 2 s wake window stays), 15 min if quiet.
   Quiet becomes "no hurry", never "never".
2. **Chase.** A `needs_answer` question unanswered past `peer_answer_age_s` (900 s) wakes the lead
   that owes it, once, naming the question. Still unanswered after a second age, it becomes the one
   operator row it is today. `re` accepts a list, so one reply can close several questions.
3. **Timers.** `wake_me(at, reason)`: one pending timer per session, fired by the sweep. Only an
   AUTONOMOUS session may set one, at most 12 a day, at least 20 min apart. The pause check-in
   becomes such a timer, owned by whoever owns the pause. This replaces backlog item 4.
4. **Stuck.** A lead woken three times in a row without reading the link becomes one "stuck" row
   for the operator, naming the link and the unread count. Today that lead is silent.

**The cap that replaces the bound.** Each link gets a token bucket in `PeerWakes`: 6 tokens,
refilling 1 every 15 min. A wake spends a token; with none left, the wake waits for the next token
and the sender is told when ("will wake the lead at about 14:30"). Genuine traffic recovers on its
own, with no operator act; a loop between two leads is held to at most 6 + 96 wakes a day per link,
and stays visible as a stuck row once nobody reads. The bound's never-decaying count, which held a
quiet link's first message of the day, is gone.

**State, with no new store.**
- `PeerWakes`: `chain` and `held` become `tokens: float` and `refilled_at`; `owing` becomes `chased`,
  the questions nudged once.
- Each session's record: one `wake_at` timer, persisted in the session file with the rest of it.
- `wakes_spent` already says what became of a wake, so stuck needs no new record.
The bucket lives in memory: a restart starts every link full, which only ever helps delivery.

**Attended and unattended.** Delivery and chasing are the same for both; a lead in a turn is never
woken (the mid-turn hold stays). Timers are AUTONOMOUS only, because an attended session has the
operator. Stuck rows and failed chases go to the operator either way.

**Worst case.** Per link: 102 wakes a day in a loop, each a turn, so a few dollars a day, and the
stuck row names it within three. Per session: 12 timer wakes a day. Per question: one chase.
Today's worst case is lower in wakes, but costs whole days of idle work (§31).

**What the operator sees.** In OPEN WITH YOU (Lane U's pane): stuck leads, questions whose chase
failed, and pending timers, drawn through `ui/typeset` (imscribe first, the operator's rule of
2026-12-12). Held-wake rows disappear. `read_links` keeps its per-link wake line.

**What it deletes or replaces** (from the map, code lines):
- The bound: the chain arms in `_peer_waking`, `_moved` (55), `_owing_wake_chains` (21),
  `WakeChainHeld` and `WakeChainReleased`, the inbox row (26), and their arms in eight UI and text
  files. About 180 lines.
- `_age_questions` (18) and the settle-time `owing` re-naming, folded into chasing.
- The pause check-in's own timer path, `_check_in_due` and its shell check (48), folded into timers.
- Item 9's HELD line becomes the "will wake at" line. bef6742's wait-wake becomes part of Deliver.
- Agent-facing text: about 1,500 characters explaining wakes, quiet, holds and re-asking (send_to_peer,
  read_links, five briefing paragraphs) shrink to "pptmstr delivers; set needs_answer if you need a
  reply".

**Migration and budget: three PRs, each net negative.**
1. *Sweep, bucket and Deliver.* Remove the bound and its UI. Code +160 / −230, tests +120 / −200.
2. *Chase, `re` as a list, Stuck.* Remove `_age_questions` and `owing`. Code +110 / −70, tests +90 / −60.
3. *Timers.* `wake_me`, with the check-in moved onto it. Code +90 / −60, tests +60 / −40.
Each lands behind the previous one, and behaviour changes are stated in its PR. There is no flag:
the old and new paths do not run side by side.

**Later: board-shaped asks (§32).** The sweep's chase state for a question is a row with an owner,
a status (asked, nudged, answered, escalated) and a due time. That is the board task's shape. A
later step can store a question as a row on the asker's board that the owner claims and completes
with a result, and the sweep drives it as it drives a task's due time. Each level then shows the
same interface, which is the holon fit the operator named. Nothing in these three PRs blocks it.

**What only the operator decides.** Whether pptmstr may wake a lead for quiet mail at all; the
bucket's size and refill; and the timer cap of 12 a day for AUTONOMOUS sessions.
