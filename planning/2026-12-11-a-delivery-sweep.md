# Peer mail is pushed into the recipient's next turn; one flag says whether it wakes

**Dated:** 2026-12-11 · **Revised:** 2026-12-12, v4: v3 corrected for its re-review ·
**Status:** approved by the operator; step 1 is built, with the departures under "As built"
below; steps 2 and 3 are not started · **Basis:** read at
c5465b3, and Claude Code's public docs (`scheduled-tasks`, `sub-agents`, read 2026-12-12); nothing
run. Code is cited as `symbol` file:line at c5465b3.

**Kept from v1, as approved:** push instead of pull; one flag, `actionable`, default true; at most
one wake per link per 60 s; from the 8th hop the spacing doubles per hop up to 1 h; a push is at
most 32,000 characters, its frame included, except as (g) says; timers at most 12 a day and 20
minutes apart.

## What differs from the design the operator approved

1. **Push reverses Decided 10.1**, which says the text "is fetched by the read, never pushed in the
   wake" (planning/2026-10-17-two-leads-in-one-window-share-a-channel.md:386-387), and Decided 9's
   rule that peer messages are "never pushed when a session comes up, only read" (:344-345). v1
   didn't say so. The operator has ruled: push (Decided, below).
2. **Mail counts as delivered only on a hand-over pptmstr can vouch for:** between turns, at once;
   during a turn, once that turn ends and the notice runs next on its own. One that joins a tool
   result, is cut short or never goes does not count, and its mail is pushed again.
3. **"Read", in what the operator sees, would mean "handed over"** unless the words change (a).
4. **A push picks actionable mail first** (b); v1 took oldest first.
5. **A message over 32,000 characters goes alone, whole** (g). v1 assumed 24,000, but body,
   `write_request.text` and `.expects` may each reach `MAX_TEXT_CHARS` (bus.py:327, 1135-1136).
6. **A push carries messages, not owed questions or charters**; `read_peer_messages` stays (h).
7. **Mail that asks nothing rides the next notice pptmstr sends**, never a turn the operator starts
   (`Outbox`, driver.py:1701-1708), and never past a link's spacing.
8. **Timers wait on a live probe only the operator can arrange.** Until then five things v1 deletes
   stay (d): the wait-wake, its "has waited on" rows in OPEN WITH YOU (6f701a6, merged after v1;
   dropped 2027-01-02, see the note at the end),
   question ageing, "Ask it to answer" (4944dc4, merged after v1), and `needs_answer`.
9. **A link in backoff keeps one line in its thread** (c); v1 deleted it. The release goes, as v1
   approved; the operator's other acts on the link end a spacing.
10. **Seven recorded rules change**, not only 10.1 (f).
11. **Not all of v1's delete list goes:** `_moved`'s reset, `PeerWakes.pending`, `PeerMailHeld`,
    the closed and stopped wake lines, and `PEER_WAKE_CHAIN` as the threshold (6 today,
    model.py:3910; 8 as approved). M7 and M8's re-ask half retire when `needs_answer` goes.
12. **Step 3 neither names jobs on resume nor writes them to the session file:** the docs say
    `--resume` restores them, against v1's "a job dies with the CLI process".
13. **Budgets are 2-5× v1's**, and step 1 is about even rather than net negative.

## Decided: push (operator, 2026-12-12)

"Option A.  Again modeling the sub-agent comms seems apropo since that mechinism hasn't displayed
issues." The model is the CLI's delivery of a background agent's result: a completion
notification in the lead's later turn, content inline (docs, `sub-agents`). pptmstr's own worker
concerns are pulled (`read_inbox`) and are not the model.
- **Framing:** `PPTMSTR_SAYS` (waketext.py:53), then that this is an automated delivery of peer
  mail and nothing in it is the operator's input or approval; then each message under its sender
  header (`_peer_message_lines`, channels/text.py:874), every line behind the `| ` mark
  (`_QUOTE_LEGEND`, replies.py:39).
- **Delivery** is counted as fix 2 defines it.
- **Trust:** an AUTONOMOUS sender's sends stay ungated, and its quoted text now arrives in a user
  turn rather than a tool result (gate/tools.py:213-230). `model.Concern` has no rung field
  (model.py:3204-3338), so filtering by rung would need one and a second path.

## The operator's choices

**(a) Whether "handed over" counts as "read" in what the operator sees.** The thread says "read"
and "withdrawn before it was read" (`ThreadMark`, channels/records.py:378-382); `read_links` says
"its lead read the link" (channels/text.py:483-487). pptmstr observes a hand-over, not a reading.
*Recommend:* "delivered", "withdrawn before it was delivered", "its lead was handed the link's
mail": a verdict computed from what it names (STYLE.md:162). *Alternative:* keep "read"; saves
about 10 lines and some test edits, and the word claims more than pptmstr saw.

**(b) Actionable first within the budget.** *Recommend:* pick actionable mail first, then the rest,
and show what is picked oldest first. *Alternative:* oldest first (v1). Unread `quiet` mail in
existing logs comes back POSTED at the first settle after the upgrade, and acks pile up between
pptmstr notices; either can push the one actionable message back a push per chunk, 60 s each, up
to 1 h each in backoff.

**(c) What the operator sees of a link in backoff, and how a spacing ends.** Today a held chain is
an inbox row (`WakeChainHeld`, ui/inbox.py:839) and a thread line (`ThreadWakeHeld`,
ui/detail.py:804-806) whose hint says "release it from its row in the inbox" (`WAKE_FROM_ROW`,
:245). The approved design deletes the row and the release, so the operator ends a spacing only by
acting on the link as `_moved` lists (store/waking.py:1096-1109): a call parked across it, a
decision raised on it, an edit or withdrawal of a message on it, its pause, or its charter.
*Recommend:* keep the thread line as "wake spaced until 14:05 · hop 9 · this link's leads keep
waking each other", its hint naming those acts; it adds no row. *Alternative:* nothing, and a link
silent for an hour reads as idle (A5, planning/2026-11-29-a-session-never-fails-silently.md:448).
Leads see the spacing in `read_links` and `read_pending` once fix 5 rebases them.

**(d) Step 3 is parked; the follow-ups stay until it lands.** v1 replaces every follow-up with a
lead's own timer (step 3), which waits on a probe in a separate, safeguarded session
(notes/2026-10-16-does-the-cli-start-turns-unprompted.md:8-14); until then `CronCreate` is refused
under AUTONOMOUS (gate/classify.py:448-449, driver.py:3422-3428). *Recommend:* steps 1-2 keep the
wait-wake (`LinkWaitDue`, intents.py:1683-1694) as it is, uncoalesced and uncounted
(store/waking.py:854-863), its rows (ui/open_pane.py:196-201), question ageing (app.py:1738),
"Ask it to answer" (waketext.py:89), and `needs_answer`, which ageing, `owed_answers`
(model.py:5757), `PeerWakes.owing` and M7 (runmetrics.py:1721) read. Their deletions move to step
3; step 2 replaces only `quiet`, so leads carry two flags; the briefing names no timers.
*Alternative:* delete them in steps 1-2 as v2 did. Then an ask delivered and ignored goes silent:
no follow-up for the lead, no row for the operator, with no date for step 3.

**(e) Old arguments refused by name.** *Recommend:* `send_to_peer` refuses `quiet` from step 2 and
`needs_answer` from the step that removes it, whatever the value, as it refuses `incident`
(bus.py:999-1004; STYLE.md:194). A resumed lead's context holds the old arguments, and an ignored
`quiet=true` silently becomes actionable. *Alternative:* translate `quiet=true` for one release;
saves a round trip, keeps a second spelling and a removal for later.

**(f) What superseding the old rules means.**
- **10.1** (text is pulled): superseded by the ruling.
- **10.6** (resume wake carries no text) and **Decided 9's rule** (:344-345, never pushed when a
  session comes up): both follow from it, since the settle pushes mail. The reason both give, a
  session's announce can land before its restore (Q5 B), still holds: the settle's push waits for
  the restore, as its wake does now.
- **10.3** (`quiet`) and **10.5** (the backstop row): given up by v1's approval; recorded now.
- **10.7 and 11** (the "unanswered too long" row): under (d) they end only in step 3. Decided 11
  is the operator's own coordination signal, "how often it surfaces is itself the signal"
  (:436-437); lead-set timers give the operator none.

*Recommend:* supersede 10.1, 10.3, 10.5, 10.6 and Decided 9's rule now; decide 10.7 and 11 when
step 3 is put for approval, with what steps 1-2 show about ignored asks.

**(g) A message over the budget goes alone.** *Recommend:* a push carries whole messages up to
32,000 characters with its frame, or exactly one longer message alone with its frame, so every
push delivers at least one and nothing loops or stalls. *Alternative:* hold to 32,000 and only
name it. Then it waits on the lead remembering to read, which Decided 10 rules out (:380-384), or
it is pushed for again every spacing and never fits.

**(h) Does a push repeat owed questions and charters?** `_peer_messages_text` (channels/text.py:916)
re-quotes every owed question whole (:954-961) and every live link's charter (`_links_lines`,
:699-732; up to 8,192 characters each, channels/log.py:172). *Recommend:* neither. A settle's push
names owed questions by id, as a settle's wake does now (waketext.py:86, 259-265), and every push
ends by saying `read_peer_messages` lists links, charters and owed questions. Its cost: a lead that
never reads never sees a charter, where today each wake sends it to the read. *Alternative:* quote
both in every push, inside the 32,000: every unanswered question and charter is re-sent whole each
time, and new mail gets what is left.

## Engineering fixes, each with the smallest mechanism

1. **Rendered at hand-over, in a fixed scope.**
   - The `PeerInboxRead` arm (store/__init__.py:1201-1305) splits into a pure view and the marks
     made from it; the read applies both at once, as now.
   - `deliver` is already a closure (driver.py:5063). The push's reads a snapshot through
     `BoardRead`, as `bus.board_world` does (bus.py:1347-1365), renders, and queries. Held text is
     never stale: a read in the meantime has already taken that mail.
   - **Scope.** A link's actionable mail and told-once items (withdrawals, closes, lifts, stops:
     store/__init__.py:1224-1276) ride only a notice carrying that link's own peer wake; its other
     mail rides any notice to the session once the link's spacing has elapsed. A worker's wake or
     another link's push never carries a spaced link's mail.
   - **The cap.** The frame (heading, the peer, the pause clauses cut as now, decisions and owed
     questions by id, each list capped as now) renders first; messages, picked as in (b), fill
     what is left of 32,000, each whole; the rest stay POSTED, named by sender and subject; (g)
     admits one longer message alone. Each push takes one message at least, so overflow ends.
2. **Counted on hand-over.** `AgentSession.wake` answers the notice's fate, not its admission
   (today True for HELD, driver.py:5064; `_drop_held` only logs, :4972-4982), from the signals that
   mark an operator prompt HANDED or JOINED (`_observe`, `_answered`, driver.py:4852-4935;
   `_noted_mid_turn` :5112). Handed between turns: counted at hand-over; no turn start is observed.
   Handed in a running turn: counted when that turn's result shows it runs next on its own. Joined,
   cut short or never sent: not counted. The driver reports THINKING at a root's `init` frame
   (driver.py:1694), not at its first assistant message (:1355-1361), so `_send_wakes` holds
   notices for more of an injected turn (app.py:1406-1416, 1493-1496). **Left open:** a notice
   handed after the CLI started a turn and before the driver read its `init` is counted into that
   turn, the limit `Outbox` states for every prompt (driver.py:1755-1760). Unmeasured.
3. **One record of what a push carried: `PeerMailHanded`, written from the fate, never at submit.**
   It names the session and, per link, the message ids, told-once items and raised decisions the
   render carried. The arms, which together name every way out of `pending`:
   - **Submit, `PeerWakeSent`** (app.py:1634-1638): writes only the `WakeSpent` record and sets
     the link's `next_wake_at`. `covered` and `told` go, with their computation (app.py:1634-1637)
     and the re-ask that reads them (store/waking.py:319-323). `pending` stays set, so mail posted
     while the push is out orders no second wake (the gate at :505), and no later wake is let go
     as "nothing was left to read" (app.py:1563) over the push's record, which `read_links` would
     then show NOT SENT (channels/text.py:481-482).
   - **Counted, `PeerMailHanded`**: clears `pending` on each link whose wake it carried; makes
     each id still POSTED DELIVERED, gives one withdrawn since `delivered_at` (so
     `withdrawn_untold`, model.py:5783, tells the lead); drops the raised decisions it carried from
     `untold` (what `told` did at submit) and the session from `owing`; sets the hop mark (fix 6)
     and `read_at` on the link's `WakeSpent`; and applies the told-once marks of `_peer_waking`'s
     read arm (closes, stops, `again`, store/waking.py:238-284), one helper both arms call. It
     re-orders while actionable POSTED mail or an untold decision remains: fix 1's overflow.
   - **Not counted, `PeerWakeSent(undelivered=True)`** (store/waking.py:286-295): marks the record
     dropped, as now, then clears `pending` and **re-orders** while anything is still owed. This is
     the arm that re-orders an uncounted push; today it "marks ... nothing the link owes"
     (intents.py:1878-1881), and that sentence changes. The new push waits the link's spacing.
   - **Dropped at due, `PeerWakeSent(dropped=...)`**: clears `pending`, as now, and re-orders
     nothing: nothing was left, or the session cannot be woken and its settle wakes it.
   - `DecisionWakeSent` stays a separate record: it is for decisions answered, `PeerMailHanded`'s
     for decisions raised, and both are written from the same fate (app.py:1664-1668).
   - **Lasting facts.** `channels.facts.said` gains an arm writing `MessagesDelivered`
     (channels/facts.py:1198-1214) and `told_facts` one writing the close, lift and stop tells
     (:1717-1734), each as the read's arm does. Neither match is closed (:1169-1172; `case _`,
     :1735): without the first a restart restores pushed mail POSTED (:1390) and pushes it again,
     without the second a told close, lift or stop is told again. Tests restore after a push. No
     body hash: nothing in `pptmstr/` emits `ConcernEdited`.
4. **One notice in flight per session.** `AppState.wakes_handed` is keyed by session, holding the
   notice's future and the links whose wakes it carried, and `_send_wakes` keeps every wake of a
   session with an entry there. A notice waits at most until the one before has a fate, at its
   hand-over between turns in the usual case. Two renders never carry the same mail or item, and a
   quiet-only notice, which carries no link wake, still has its fate read.
5. **Spacing lives in the store and is read every frame.** `PeerWakes` gains `next_wake_at`;
   `SessionWoken` (effects.py:651) carries no time. `_send_wakes` compares it with `frame_now` each
   frame, on the same clock (app.py:1355, 3217); the operator's act resets it in `_moved`
   (store/waking.py:1096) and the wake goes next frame. `wake_due` stays the 2 s window
   (app.py:1427); spaced wakes stay when due ones go, not all popped together (:1497-1498). Every
   reader of `PeerWakes.held` is rebased or goes: `_wake_said` (channels/text.py:462-467) says
   "spaced until HH:MM"; `HeldWake` (pending.py:218-223, :396-401; pendingtext.py:345) lists spaced
   wakes; the thread rows (model.py:6353) feed (c); `at_rest` (launchrequest.py:1300) and the
   wait-wake and check-in guards (store/waking.py:835-844, 871, 1240) read "in backoff"; the inbox
   row and its count (store/waking.py:1200-1210, model.py:6158) go.
6. **Hops.** `PeerMailHanded` adds the session to `PeerWakes.woke` for each link it carried; the
   root's `StateChanged(AWAITING_INPUT)` after its turn's result clears it (driver.py:4562). An
   actionable `PeerSent` on link L while in L's `woke` is a hop on L, added to the existing
   counter; the per-order `+ counted` (store/waking.py:520) goes, so no re-order counts; a lead-set
   check-in still counts (:848). Any other actionable send, or the operator's act, resets it. The
   wait-wake is unchanged (d). **Slack:** a turn with several results reads idle early
   (driver.py:4562), as does a second prompt the `Outbox` admits while one is owed (:1784); both
   fail toward more wakes, still spaced.
7. **Logs.** `MessagePosted.needs_answer`/`.quiet` have no defaults (channels/facts.py:262-264), and
   the codec makes a missing one `Malformed` (journal/codec.py:198-200). So new builds keep writing
   `quiet = not actionable`, and `needs_answer` (false once it goes), and read actionable as not
   `quiet`. "Can't be quiet" (bus.py:1121, 1171) becomes "cannot be actionable=false", and the
   rule that `quiet` and `needs_answer` cannot both be set (bus.py:1029-1033) becomes "a message
   that needs an answer is actionable" while both flags live.
8. **What shrinks rather than goes.** `_moved` loses `WakeChainReleased` and the release of held
   wakes (store/waking.py:496), and keeps the operator's reset. `pending` stays and `held` goes.
   `PeerMailHeld` (model.py:1579) stays: mail on a link that isn't live can't be pushed. The
   question rows beside it in `_owing_peer_mail` (store/waking.py:1265) go with question tracking.
   `closed_wake_line`/`stopped_wake_line` (waketext.py:451, 411) stay for a lead with no mail.
9. **runmetrics.** M7 (runmetrics.py:1714-1797, at :1721) and M8's `candidates` and
   `asked_while_unread` (:1810) read `needs_answer`; written false, they would report zero as
   Measured while tests/test_runmetrics.py, fed `needs_answer=True`, stays green. Both retire with
   `needs_answer`; M8's `quiet` count stays; reports under planning/metrics/ stand.

## Steps

1. **Push, spacing and the volley backoff.** Fixes 1-6 and 8; removes the bound (`WakeChainHeld`,
   `WakeChainReleased`, their rows and arms). Rests on the ruling and (a), (b), (c), (g), (h).
2. **`actionable` replaces `quiet`.** Fix 7 and the refusal (e); removes nothing (d) keeps.
3. **Timers, then what they replace**, after the probe, in two commits: **3a** admits the Cron
   tools and `Monitor` with caps; **3b** removes the wait-wake and rows, `owing`, question tracking,
   "Ask it to answer", `needs_answer` (refused by name from here), M7 and M8's re-ask half, and
   briefs leads on timers.

**What 3a needs.** The Cron tools, `Monitor` and `ScheduleWakeup` are in no table:
`REQUIRE_APPROVAL` (gate/classify.py:448-449), refused under AUTONOMOUS (driver.py:3422-3428).
Admit `CronDelete` and `CronList` with `CronCreate`; send `Monitor` through Bash's checks
(gate/classify.py:429-434); record jobs for the caps only, since resume restores them. Caps admit
one-shots, and recurring jobs whose 24-hour scan shows equal gaps of at least 20 minutes: the docs
give an uneven job a different delay each run, which can bring real gaps under 20. Recurring jobs
expire after 30 days, or 7 on a CLI before 2.1.330 (this tree describes 2.1.300); the ledger drops
a job at its expiry. **The probe must establish** whether cron fires under the SDK's streaming
input; the fired turn's `origin` (`_answers_a_prompt`, driver.py:1645, reads none or "human" as
ours); whether `resume=` restores jobs; whether PreToolUse fires for the Cron tools and `Monitor`,
and whether the sandbox wraps it; the tools' shapes and job id; the bundled CLI version. Live
probes run only in a separate, safeguarded session (notes/2026-10-16:8-14), which the operator
arranges.

## Budgets (estimated from reading, not measured)

| Step | v1 code | v4 code | v1 tests | v4 tests |
|---|---|---|---|---|
| 1 | +130 / −230 | +400–450 / −400–500 | +110 / −200 | +400 / −450 |
| 2 | +30 / −490 | +60 / −80, ~200 edited | +30 / −400 | +60 / −50, ~400 edited |
| 3a | +70 / −20 | +220–260 / −10 | +50 / 0 | +250 / 0 |
| 3b | (in 1-2) | +40 / −1,050–1,200 | (in 1-2) | +60 / −1,300 |

- Step 1 adds to v3 the `told_facts` arm, the shared told-once helper, the undelivered re-order,
  the session-keyed `wakes_handed` and the rebased held readers. It deletes less by what (d) keeps:
  about 160 code lines of wait-wake and rows, and about 80 of `owing`.
- **If (d) is declined:** step 1 is +400–450 / −650–750 code, +400 / −750 tests; step 2 is
  +80 / −900–1,050 code, +100 / −1,000 tests (~400 edited); there is no 3b.
- No smaller version is worth having now that push is decided.

## The Decided entry, and where the old rule is written

New **Decided 14** in planning/2026-10-17-two-leads-in-one-window-share-a-channel.md, after 13:
"**Peer mail is pushed into the recipient's next turn** (operator, 2026-12-12, quoted in
planning/2026-12-11-a-delivery-sweep.md, which holds the design). Supersedes 10.1, 10.6 and
Decided 9's rule that peer messages are never pushed when a session comes up, and records 10.3 and
10.5 as superseded by that note's approval. The text arrives quoted under pptmstr's heading, as the
CLI delivers a background agent's result. It counts as delivered when pptmstr hands it to the CLI
between turns, or when the turn it arrived in ends and it runs next on its own; pptmstr sees the
hand-over, not a reading. A recipient's pending wake clears when the push's fate is known, and a
push not taken is pushed again." Items 10.1, 10.3, 10.5, 10.6 and Decided 9's rule gain "Superseded
by Decided 14"; 10.7 and 11 gain it in step 3b if (f) is ratified then.

Step 1 rewrites the code that states the old rule: waketext.py:244-247 and 91-92,
gate/tools.py:224-230, bus.py:1893-1895, model.py:3983-3984, and `PeerWakeSent`'s docstring
(intents.py:1856-1881).

## Settled in the build

- The fate's shape: which links' views the render carried, returned through the future.
- `_wake_said`'s words for a push handed whose fate is not yet known, now that `pending` spans it.
- A stop or check-in wake a push in flight empties is let go without replacing the push's record.
- A fate from a run that a `SessionSettled` has since cleared marks nothing.
- The frame's exact layout, and its line for the one oversize message.

## As built (step 1)

Step 1 was merged as PR #79.

Code +1,646 / −870 and tests +2,325 / −698, against the +400–450 / −400–500 and +400 / −450 above;
the operator accepted step 1 as one commit at that size.

### Ruled (operator, 2026-12-13)

The operator ruled on the three points the build left for them, in one sentence relayed by the
coordinator: "I'll take the the three recommendations."

- **(a) A withdrawal after delivery is told in pptmstr's voice.** When the operator withdraws a
  message after its push was delivered, pptmstr tells the receiving lead that the operator withdrew
  message <id> after it was delivered. It is built as its own small PR after step 1, not in step 1.
  Built in the follow-up: a push the session took that carried a message the operator had since
  withdrawn stamps `Concern.handed_after_withdrawal_at`, in memory only (no `MessagesDelivered`, no
  log change), and the lead is told once, apart from sender withdrawals, by the next push and by
  `read_peer_messages`. After a restart nothing is told, since the stamp is not logged. The
  operator's reason is not shown to the lead. The operator can withdraw only a posted message, so
  the lead is told it was withdrawn "while it was on its way to you", and not "after it was
  delivered" as ruled; the wording is flagged to the operator in the PR description. Known limits:
  `read_peer_history` does not show such a message; a read taken before the push that carried the
  tell is taken tells it twice (the same race a sender's withdrawal has); `send_to_peer(re=<id>)`
  on such a message answers "withdrawn before it was read", since the reply for a message that was
  read says its sender withdrew it; a message the operator withdrew while its push was out is
  stamped whether or not it was edited meanwhile, but a sender's withdrawal after an edit is not
  told. Two more: if the operator edits a message, the push carrying the old body is taken, and
  the operator then withdraws it before a re-push, the lead is never told (fixing that needs a
  record that a version was handed while the message was posted); and a correction the operator
  withdrew in flight does not supersede what it replaced (`superseded()` reads `delivered_at`), so
  the lead saw the correction but the original stands.
- **(b) "Withdrawn before it was delivered" is a known limit.** The operator's thread says it in
  that case although the session was handed the text. The log-format change that would fix it, with
  its rollback story, is a separate later item.
- **(c) Decided 14 is kept for step 1.** A push handed between turns whose own turn then ends in an
  error result is counted taken at the hand-over; that is a known limit.

Where the build departs from this note:

- **The fate** is the text not taken, or which links' mail the push carried (`MailCarried`: the
  ids, whether the link's own wake rode it, the lift and stops told). A render that yields nothing
  is a push not taken.
- **Closes are not carried by a push.** A close is told by a read alone, so a closed link's push
  hands nothing over. Told-once items (lift, stops) ride only with a live link's own wake.
- **Spacing is set by mail wakes only**, and only for a session pending on the link; stop,
  check-in and wait wakes are not spaced. Raises are spaced but are not hops, so they never back
  off. The 8th hop waits 120 s, the first doubling.
- **A check-in a lead set, on a link in backoff, goes to the operator.** One the operator set wakes
  its owner and counts nothing, as before.
- **A wait-wake on a link in backoff waits for the link's spacing to end, and for the message it
  waits on to be delivered and `peer_wait_wake_s` to pass**, then fires once, so never in the frame
  of the push that delivers it; the shell holds it (`_check_for_waiting_leads`) and the store
  never drops it.
- **A push handed during a turn counts as taken when the turn it runs as opens** (the next root
  frame), not at the result that shows it queued: a run that ends first leaves it not taken. A push
  the run loses anywhere is settled not taken when the run ends.
- **While an error result stands for the run, pptmstr hands over no push but the limit retry's own
  wake for that failure.** (An operator's prompt and a mode-change notice are still handed.) The
  error is the root's last error result, rate limit or not, held for a retry or not, and it stands
  until the next good result clears it (`_failure`, set and cleared in `_emit_taken` by both read
  loops; the retry's own turn clears it as any good result does). A push such a result releases, one
  offered while it stands, and one in flight at its hand-over are withheld and settle not taken
  (`_wake_now`); one the client had taken by the time an error result was read settles not taken at
  its hand-over; one counted into a turn whose result is an error settles not taken at that result.
  The check is made again right before the query, with no await between, so an error read while a
  push's text was written withholds it. The rule does not ask whether the limit is held or whether a
  rejection is read before or after its result. The cost is a delay during a hold and never a false
  mark: once a good result clears the error the store orders the push again
  (link mail; the ask-to-answer wake and the charter tell are plain texts with no store order, so
  the session keeps each one it withheld, and each one an error result settled not taken, once per
  distinct text, and offers it once after the state of the next good result is said,
  `AgentSession._keep` and `_send_withheld`; a text kept again moves to the end, so the last one
  sent is the newest; a run that ends first loses it, as any wake). The retry's wake is exempt only
  for the failure standing when it wakes, and only while that is still the one standing
  (`_Notice.retry_for`): a failure
  read after the wake exists, before or after the rejection that explains it, withholds it (an
  error that is no rate limit does not cancel the retry, and a wake already held behind a turn
  that ends in one is withheld all the same), and that failure's own hold arms its own retry. A
  failure read while the retry sleeps is not told apart, as the known limits below say. The retry's
  wake, handed between turns, is counted taken at its hand-over, and the failure is reported again
  when it is not taken and still stands. **Three paths
  remain that can lose a push.** A good result releases a wake while an injected turn's error result
  sits unread behind it in the stream: the wake settles taken at its hand-over, and that cannot be
  stopped without reading ahead of the stream. A push handed between turns whose own turn then ends
  in an error result is counted taken at the hand-over (Decided 14, below). And its mid-turn
  analogue: a push handed in a turn no tool result joined is moved to `_notices_next` at the good
  result and settled taken at the next init, and that turn can then end in a 429. Whether the CLI
  runs a queued prompt after an error result, and whether it closes its stream after one, is
  unmeasured; a live probe is the operator's to arrange.
- **A push not taken records why** on the link's wake line (`AgentSession.wake` answers `Taken` or
  `NotTaken(why)`, and the pool forwards it): pptmstr withheld it because its session's last turn
  ended in an error result (never handed), pptmstr handed it over after an error result had ended
  that turn, pptmstr was still handing it over when the turn under way returned a result or read a
  tool result, no client, joined to a tool result, the turn it was queued into was interrupted
  (whether its session then ran it is unmeasured), the run ended before the turn it was queued for
  opened, pptmstr read an error result after it handed it over, or handing it over or writing it
  raised an exception of a named type. The cause is recorded where it happens, and a not-taken
  settle with an empty cause raises (`_Notice.settle_not_taken`).
- **A push whose text raises** is logged, settles not taken and does not end the run.
- **A fate read after a later run took the session's id marks nothing** (`_Handed.run`), as the last
  bullet of "Settled in the build" says: the later run's settle orders what was owed again, so the
  cost is a duplicate push and never a loss.
- **A message edited between the push's render and its fate is not marked delivered**: a hash of
  each rendered body travels with the fate (`MailCarried.digests`, in memory, never logged), so the
  edited text is pushed again.
- **A push handed between turns whose own turn then ends in an error result is counted taken at
  the hand-over**, kept per Decided 14 and a known limit (ruled (c) above), whereas an operator's
  prompt in that position is given back. Moving the count to the turn's result would close the gap
  and cost the between-turns case its simplicity.
- **A turn end that goes to SUPERVISING clears the hop mark**, as one that waits for input does.
- **`WakeSpent.read_at` is set by a push taken**, and a stop or check-in wake a taken push emptied
  is let go without a line.
- **A message its sender withdrew before its push was taken** is marked delivered and stays
  withdrawn; the link's log folds `MessagesDelivered` onto a withdrawn message by setting its time
  alone. One the operator withdrew in that window is not marked, so its lead is never told its
  sender withdrew it and the operator's reason is never quoted as the peer's
  (`Concern.withdrawn_by_operator`, held in this run and not logged: no log format changes). Its
  lead, which was handed the text, is told in pptmstr's voice (the entry under (a) above).
  **The operator's thread then says "withdrawn before it was delivered"** although the session
  was handed the text; that is an accepted known limit (b above), and the log-format change that
  would fix it is planned as a later item. No change to that is possible without a log that says
  who withdrew: marking it delivered would read "delivered, then withdrawn by its sender", and a
  restart, restoring one withdrawal record whoever made it, would tell its lead its sender
  withdrew it.
- **pptmstr's own tells (withdrawals, lifts, stops) stand before the PEER MAIL heading**, which
  appears only when the push carries messages; a push's size is a hard cap, the least preferred
  message leaving, but only after the names of those left have been cut to a count; the count
  stays whenever mail is left behind and two or more messages are carried, and goes only for a
  lone message that fits the budget by itself but not with the count. The one
  exception is a single message over the budget on its own, which goes alone and whole (g).
- **The push's line leaves superseded messages out of its count**, and its closing line appears
  only when the push carries link mail.
- **`send_to_peer`'s reply is rewritten as well**, beyond the places listed under Decided 14: it
  said a message waits until its lead calls `read_peer_messages`, which a push makes false.
- **Not built:** THINKING at the session's init. A sub-agent's init carries no parent tool id, so
  `_of_a_root_turn` cannot be shown to skip it.

**Known limits, faithful to this note:**

- An edit and the sender's withdrawal of the same message, both between the push's render and its
  fate, leave the message without a delivery time: its lead, which was handed the original, is never
  told it was withdrawn.
- The pick loop's fixed reserve for naming what is left can leave behind a message that would have
  fit with a count; it waits one spacing.

- Hops are counted per link, so three or more leads relaying around a ring of links, each forwarding
  what it was pushed on to the next, never back off and wake one lead per link about every 60 s.
- A decision raised on a link is spaced like mail but is no hop, so it never backs off.
- The hop mark can be cleared in the middle of a pushed turn when the last worker stops during it
  (the drain returns and `run` says AWAITING_INPUT for the earlier result); the lead's reply in that
  turn then resets the chain. It predates step 1 and is rare. After SUPERVISING, a resent kept text
  or a released push is handed before the drain, and one the drain itself releases is handed after
  SUPERVISING is said inside it, so the AWAITING_INPUT said once the drain ends can overwrite that
  turn's THINKING on the card; the drain end speaks for an earlier result.
- A kept text is resent as written, hours later, without re-checking that it still holds (for
  example, its question was answered, or its link closed).
- The SDK's transport may write a push's bytes after pptmstr's last check (an uncontended lock
  yields once before the write), so an error read in that tick is followed by the bytes. It is
  settled not taken, so the worst case is a duplicate.
- `_RUN_ENDED` also covers a cancel of the limit retry inside `query`.
- A retry held for reset R is not cancelled by a later error that is not a rate limit, nor by a 429
  whose reset is beyond `LIMIT_HOLD_MAX_S` (a weekly limit, say), when either is read while the
  retry sleeps. The wake takes the failure standing when it wakes as its own (`_Notice.retry_for`),
  so at R it tells the session the rate limit has reset into a standing failure. Only a failure
  read after the wake exists withholds it. It predates step 1.
- A retry wake held behind a turn that ends in a good result is still handed, whatever the turn
  said. It predates step 1.

**Later:** asks shaped like board rows, which the owner claims and completes, sit on top of push as
a board record, not as a mail state.

## 2027-01-02: the "has waited on" rows are dropped

The OPEN WITH YOU pane is removed (operator feedback of 2027-01-02, following dq-4c16d0cb7601),
and the linked-lead wait rows (`ui/open_pane.py`, cited in (d) above) go with it, on the
coordinator's ruling for this branch.

A `needs_answer` question is a NEEDS YOU row (`PeerQuestionUnanswered`), but a wait is not always
one. `Snapshot.lead_waits` skips only a quiet last message (`model.py:5660`), so a wait
also stood for a non-quiet message that asked no question. With the rows gone, the operator no
longer sees a wait in these cases, where no NEEDS YOU row stands for it:

1. The last message is not quiet and did not set `needs_answer`: it is never a
   `PeerQuestionUnanswered`.
2. The question has not reached the waited-on lead. An unread question raises a row only when its
   recipient's session is not running (`store/waking.py:1327-1331`); a running one is woken for it.
3. The question was received and is still inside the answer age: `peer_answer_age_s`, 900 s
   from delivery by default, against `peer_wait_wake_s`, 1800 s from the waiting lead going idle
   (`settings.py:213-220`).
4. The operator dismissed the question's row.

The wait-wake itself is unchanged: `LinkWaitDue` (`app.py`, `_check_for_waiting_leads`) and
`store/waking.py` (`_wait_due`) still wake the waited-on lead once, as `PEER_WAITING`, and it sees
that wake in its conversation. Question ageing and `needs_answer` stay as (d) recommends.
