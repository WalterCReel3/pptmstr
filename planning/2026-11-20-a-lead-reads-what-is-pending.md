# A lead reads what is pending in one call, and a link can be paused

**Dated:** 2026-11-20 · **Status:** built in `807c4e1` (`read_pending`, the pause records, `pause_link`
and the briefing's `read_pending()` step); the O items below are as written. Nothing here is decided by the operator
except what is quoted under "What the operator has said"; every R is the builder's proposal and
every O is open. · **Found by:** inventory items B4 and B5 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md),
from `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` §3 row 9, §4.8, §5, §7.4 and
§7.5. · **Evidence:** HEAD `a28f951`, with other tasks of this round writing the tree. **Read**:
`model.py` `Snapshot.owed_answers`, `awaiting_answer`, `questions_unread`, `peer_held`,
`withdrawn_untold`, `peer_index`, `whose_move`, `PeerWakes`, `WakeChainHeld`, `PeerMailHeld`;
`board/digest.py` (module docstring, `Digest`); `bus.py` `read_digest`, `READ_DIGEST`;
`commandbus.py` `_command_listed`; `boardlog.py` `AnswerDelivered`; `channels/records.py`
`Channel`; `channels/facts.py` `owes_close`; `app.py` `_check_for_overdue_commands`. **Relayed**:
the link record's R3 claim that a record kind an older build does not know makes its relink sweep
close the link (I read `owes_close` but did not trace an unknown kind into `restore`'s `stray`
or `stopped`), and the retrospective's own observations. Nothing was run.

Depends on [`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md)
(the "link record"): every peer reading below is only as true as its link-2 build makes it.

## What the retrospective asked for

- §5, the resume that worked: "a fixed resume sequence: reread file, then `read_peer_messages`,
  `read_inbox`, `read_board`, `read_commands`, `read_decisions`, then reconcile." And the
  candidate: "pptmstr could generate the Pending table itself from unanswered `needs_answer`
  messages, open commands and open decisions, and expose it as one call (`read_pending`)." [inf]
- §4.8: the state file's "Pending table keyed by `c-…`, `cmd-…`, `dq-…`" made a cold coordinator
  resumable; its successor grew it from 17 KB to 36 KB "by writing on every state change".
- §7.4: "one call returning unanswered asks, open commands, open decisions, held messages and
  dropped links across the session."
- §3 row 9: "Paused lead learned its resume condition from a survey a week later." Mechanism:
  "Pause is a message, not a state." Candidate: "A pause primitive: trigger, owner, check-in
  date, artifact instructions, voided relays."
- §7.5: "pause a link with trigger, owner and check-in date." The lab lead's rule (§6): "Every
  hold or handoff names the resume trigger and its owner."

## What the operator has said that bears on this

Only these, quoted from the inventory and the link record. None of them rules on B4 or B5.

- E3 (`dq-9c155bbf34f9`): "Each lead knows it's own links and can report. A survey from a
  coordinator should be able to gather a full view of the call graph."
- E1 (`dq-60150a946159`): "A ruling goes to the link and the sessions need to know how to
  propagate. Lean into the LLMs in this case."
- Link record scope: "Links are specific to instances of sessions for now"; "Message history
  shouldn't be large. I'm not worried about the data set."

## Part 1 — `read_pending`

### What is already in the store (read)

| Wanted | Where it is today |
|---|---|
| Questions the lead owes | `owed_answers(session, EVERY_CHANNEL)` |
| Its questions the peer has not been handed | `questions_unread()`, filtered on sender |
| Its questions handed over and unanswered | `awaiting_answer()`, filtered on sender |
| Mail waiting for it | `peer_unread(session, link)` per live link; quiet vs not on `Concern.quiet` |
| Held mail, both ways | `peer_held()`, filtered on sender or recipient |
| Withdrawals it has not been told of | `withdrawn_untold(session, links)` |
| Held wakes, both members | `peer_wakes[link].held` |
| Whose move each link is | `whose_move(link, peer_index())` |
| Commands open, and ended but unread | `Command.state`, `Command.first_delivered_at` (`commandbus._command_listed`) |
| Decisions open, and answered but unread | `Decision.is_open`, `first_delivered_at` (persisted as `decision-delivered`) |

Two of these are not true across a restart today, and read_pending must not be built before they
are: `awaiting_answer`'s docstring says a question answered in an earlier run reads as unanswered
when only the asker was resumed (link-2 fixes this by reading conversations from link logs), and
`Command.first_delivered_at` is not on disk (cmd-1, inventory A2). `PeerWakes` is run-only by
design, so after a process restart no wake is held and read_pending rightly lists none.

### Requirements (proposed)

- **R1 — reading it changes nothing.** read_pending is a projection of the snapshot read the way
  `why_blocked` reads the board, not an intent with a mark. It hands over no message, stamps no
  command or decision as read, and moves no digest mark. Reading peer mail is the acknowledgement
  (link record R7) and reading a command's end is what `first_delivered_at` records; a summary
  that set either would tell a lead it read what it only counted, which is A2's defect again.
  So unread mail, unread command ends and unread answers are listed by id and count, never by
  body, and each section names the call that reads them.
- **R2 — what it includes, in this order:**
  1. *Owed by you:* questions you were handed and have not answered (id, link, from, age, the
     subject clipped), then mail waiting on each link as "N need an answer, M quiet" (the same
     split link-4 gives the wake line, B6), then withdrawals not yet told.
  2. *Owed to you:* your questions not yet handed to the peer, and handed and unanswered, each with
     the peer's session state (running or not, from `wakeable`), so "they have not read it" and
     "they cannot read it" are told apart.
  3. *The operator's:* your commands asked or running, your commands ended whose end you have not
     read, your decisions open, and your decisions answered or dismissed that you have not read;
     open decisions the lead across one of your links raised on it (Decided 12); wakes held on your
     links (yours, and the peer's: a message you send will not wake it until the operator acts).
  4. *Your links:* one line each from link-4's own-links report: name, peer, whether its session is
     running, live or closed, `whose_move`, mail held each way, and the pause (Part 2). A closed
     link appears while it still holds mail or a question; otherwise it is left out, so the list
     does not grow with history.
  5. *Your inbox:* the count of team concerns waiting (`inbox_of`), pointing at `read_inbox`. The
     board is not here: it is `read_digest`'s and `read_board`'s.
- **R3 — bounded like the other reads.** Each section lists at most a fixed number of entries,
  oldest first, and says how many more there are and which call returns them
  (`read_peer_messages`, `read_commands`, `read_decisions`, link-4's history read). An empty
  section is said by name, as the digest's slots are, because a section left out reads as one that
  does not exist. The whole reply is held under the bound the bus already enforces on replies.
- **R4 — a lead's own session's, and only its.** It lists only links the caller's session is a
  member of (E3, link-4's property), and the commands and decisions asked anywhere in the caller's
  session, its sub-agents' included, each marked with who asked: the same records
  `read_commands` and `read_decisions` list for a lead, so the one call shows nothing those reads
  would not and leaves out nothing they would (pend-1b, 2026-11-22; pend-1 read this as the lead's
  own only, which hid a sub-agent's open command from the resume sequence). A command whose end
  nothing records the reading of -- `Command.unread` is None on an ended command an older build
  recorded (cmd-3) -- is listed as "no record of whether it was read", neither left out nor
  called unread. Offered to leads only: a sub-agent has no links.
- **R5 — every agent-written text is quoted and clipped.** Subjects and questions are an agent's
  words, rendered with the same quoting the board uses; everything else is composed from structure.

### How it differs from `read_digest`

| | `read_digest` | `read_pending` |
|---|---|---|
| Question it answers | What happened in my round, for the operator | What must I reconcile before I act |
| Scope | The session's board | Links, commands, decisions; the board only by count |
| Time | "Since my last digest"; moves `digest_read_at` | Now; moves nothing |
| Slots | changed, waiting on operator, unverified, incidents | owed by me, owed to me, the operator's, links, inbox |
| Reader | The lead, to report at the end of a round | A lead resuming, or before relaying state |

They overlap on what waits on the operator: the digest's *waiting* is `needs_you` for the session,
and read_pending's third section lists the same commands and decisions from the asker's side. The
overlap is kept rather than folding one into the other, because the digest moves a mark and
read_pending must not (R1), and a lead after compaction needs the second without losing its round's
mark. Folding pending into the digest as a fifth slot was considered and rejected for that reason.

### What it does not replace

- The per-initiative state file (§4.8). PR heads, rulings verbatim and "as of" times live outside
  pptmstr; read_pending replaces only the Pending table the file had to keep by hand.
- §3 row 1's staleness of relayed state. read_pending says what is open in pptmstr, not whether a
  PR merged; `as_of` and `status` are B3's (`2026-11-20-a-message-says-what-it-supersedes.md`).

## Part 2 — pausing a link

### What a pause is (proposed)

- **R6 — a pause is a state of a link, with five fields:** who is paused (a member session), the
  trigger that ends it (text), its owner (the other member, or the operator), the check-in (a
  wall-clock date, as `Channel`'s times are), and what the paused side leaves behind (text: the
  retrospective's "artifact instructions"). Who set it and when are recorded. A link holds at most
  one pause; setting another replaces it, and the replaced one is kept in the log.
  The retrospective's fifth field, "voided relays", is not a pause field: what a message voids is
  B3's `supersedes`, and a pause message that voids earlier relays says so with it.
- **R7 — it is the link's, not the session's.** A coordinator holding six links is never paused as
  a whole; the lab lead is paused on its one link. Links are per session instance (operator's
  scope above), so a fresh session is unpaused because it is relinked.
- **R8 — a pause takes nothing away.** Sends are accepted and delivered both ways, and wakes are
  ordered as now. Refusing sends was rejected: the resume message has to arrive, and a link that
  turns mail away is the "dropped silently" class (§2.6). Suppressing the paused side's wakes was
  rejected: that is `quiet` again, and §2.1's quiet state changes were exactly what went unread.
  pptmstr does not stop the paused session either; a pause is a recorded agreement, not
  containment.
- **R9 — what it changes is what everyone is shown.**
  - Every read of the link (`read_peer_messages`' header, the wake line, link-4's history and
    own-links report, read_pending's links section) carries the pause: paused member, trigger,
    owner, check-in, left behind.
  - The operator's thread header and card show it. `whose_move` gains a tier between member and
    idle: a link with nothing owed and a pause in force is *paused*, naming the owner, rather than
    *idle*. Anything owed still wins: unread mail on a paused link is the reader's move as now.
- **R10 — the check-in surfaces when it passes.** The shell compares the wall clock with each
  pause's check-in each frame, as `_check_for_overdue_commands` does for commands, and emits one
  `LinkCheckInDue` per pause and check-in; the store stays pure. Then:
  - Owner is a member lead whose session is running: one wake on the link naming the pause and that
    its check-in is due. It is pptmstr's wake, not an agent's, so it neither counts toward nor
    resets the wake chain; one per check-in date, so it cannot loop.
  - Owner is the operator, or a member whose session is not running: a NEEDS YOU row for the link,
    and `whose_move` makes it the operator's since the check-in. The 2026-10-18 reason for not
    raising rows on closed links (a run-scoped dismissal returns every restart) does not apply: this
    row is not dismissed, it ends when the pause is renewed with a new check-in or lifted, and while
    neither has happened it is still true after a restart.
- **R11 — who sets and lifts it.** Either member lead (a `pause_link` tool, which also renews and
  lifts; a message saying "resume" lifts nothing) and the operator (from the link's menu) may pause, renew or lift.
  Lifting records who lifted it and is told to both members on their next read or wake. The case
  for leads and not the operator only: in the retrospective the coordinator, not the operator,
  paused the lab lead; a pause grants and removes no capability (R8), so it is not a permission
  question; and operator attention is the resource every digest and wake design here is built to
  spare. This is the builder's proposal and is O1 below.
- **R12 — stored beside the link's records, not among them.** The link record's R3 says a record
  kind an older build does not know, in a link's top-level log, makes that build's relink sweep
  close the link (relayed). Pause records therefore go in their own subdirectory of the link's
  directory (`channels/<name>/<link-id>/pauses/`), invisible to builds from before link-1 and to
  link-1's message reader alike, so neither build has to learn a kind it does not read. A pause on
  a link that closes ends with it; closing a paused link (close-1's confirm) names the pause.

## Open

- **O1 — may a lead pause, or only the operator?** R11 proposes either member and the operator. The
  alternative, operator only, makes every pause visible to the operator at the moment it is made
  and costs a decision round trip per hold. Not ruled; the build plan below builds R11 and the
  operator-only variant is one refusal in the tool.

  *2026-11-20, ruled (`dq-3e23fd1c1283`):* "If either can end then either can pause." O1 is
  settled by it, as the inventory's B5 records it: pausing and ending a pause are symmetric;
  either member lead and the operator may pause, renew and lift, which is R11 as proposed, so the
  operator-only refusal is not built. A lead's renewal of its own pause stays bounded. The team
  settled how (unattended session; not an operator ruling): a check-in wake whose check-in a
  member lead set or renewed counts toward the link's wake chain (`PeerWakes.chain`) like a wake
  an agent's message ordered, so repeated near check-ins are held at `PEER_WAKE_CHAIN` and come to
  the operator; a check-in the operator set neither counts nor resets the chain, as R10 says. No
  check-in wake ever resets the chain. Reason: it reuses the one bound pptmstr already has on
  agents waking each other, rather than a minimum check-in interval that would be a new constant.
  pause-3 builds it.

  *2026-11-22, addition (team decision, unattended; built in pause-3d):* the operator pausing,
  renewing or lifting a pause from the link's menu is the operator acting on that link, so it
  starts the link's wake chain again and releases a held chain, as the other operator acts in
  `store.waking._moved` do. A lead's pause, renewal or lift does not, and a refused one does not.
  The check-in rule is unchanged: no check-in wake resets the chain. How a check-in is told once:
  the store marks the exact pause told (`PeerWakes.check_in`, a `CheckInTold`), so a renewal, a
  lift or a close leaves the mark matching nothing and it drops; and whether it went to the owner
  (a wake) or the operator (a `CheckInDue` row) is fixed when it is told, so an owner resumed
  later is not left with neither. A wake held by the chain also raises the row. The mark is this
  run's; telling once across a restart is pause-3e's.
- **O2 — does a pause owner have to be a member or the operator?** A coordinator may want to name a
  third lead (the provider whose PR is the trigger). That lead is not on the link and cannot read
  it (E3), so R6 limits the owner to a member or the operator; a third party is named in the trigger
  text. Open whether that is enough.
- **O3 — the check-in's grain.** A date or an instant; time zone is the operator's machine's. R10
  works with either.
- **O4 — does read_pending replace the resume sequence in the leads' briefing?** Proposed: the
  briefing's resume step becomes "read_pending, then the reads it names", after link-4 and
  prop-1's briefing land. Who writes that line is the template task's.

## Not doing

- A board section in read_pending (R2.5): the digest and the board own it.
- Pausing a whole session, retiring one, or transferring its links (§3 row 12): the operator left
  successors out of the link record's scope.
- A pause that refuses or quiets mail (R8).

## Build plan

Each depends on the link record's builds; none starts before link-2 and link-4 are complete.

| Task | Writes | Must not break |
|---|---|---|
| **pend-1** — the `pending(snap, session_id, now)` projection, pure, and its text (R1-R5) | `pptmstr/pending.py`, `pptmstr/pendingtext.py`, `tests/test_pending.py` | Reading it never marks a message, command end or answer as read. |
| **pend-2** — the `read_pending` tool, leads only, read off the snapshot as `why_blocked` is | `pptmstr/bus.py`, `tests/test_peer_tools.py` | A lead sees only its own links, commands and decisions. Waits on pend-1, cmd-1, link-4. |
| **pause-1** — pause records in `pauses/`, the fold, and the `Snapshot` field (R6, R7, R12) | `pptmstr/channels/log.py`, `pptmstr/channels/facts.py`, `pptmstr/channels/records.py`, `pptmstr/model.py`, `tests/test_channels.py` | A build from before link-1, and link-1's reader, read, list and sweep a paused link's directory exactly as an unpaused one. |
| **pause-2** — `pause_link` and lifting, the operator's menu action, intents and store arms (R11) | `pptmstr/bus.py`, `pptmstr/intents.py`, `pptmstr/store/__init__.py`, `pptmstr/ui/session_menu.py`, `tests/test_peer_tools.py`, `tests/test_session_menu.py` | A pause never refuses, holds or quiets a message (R8). |
| **pause-3** — the pause in every read and wake, `whose_move`'s paused tier, the check-in clock, wake and row (R9, R10) | `pptmstr/channels/text.py`, `pptmstr/waketext.py`, `pptmstr/model.py`, `pptmstr/store/waking.py`, `pptmstr/app.py`, `pptmstr/pendingtext.py`, `tests/test_peer_wakes.py`, `tests/test_pending.py` | A due check-in is told to its owner, or to the operator when the owner cannot be woken, exactly once per check-in, and never resets the wake chain. |
| **pend-3** — the briefing's resume step (O4), once ruled | `pptmstr/templates.py`, `tests/test_templates.py` | The briefing names only tools that exist in this build. |

Files touched by both Part 1 and Part 2 (`bus.py`, `model.py`, `pendingtext.py`) order these by
`depends_on`, not by directory, because the board orders only exact paths.
