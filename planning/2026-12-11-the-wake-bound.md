# The wake bound: what it is, and the operator's options

**Dated:** 2026-12-11 · **Status:** read-only note beside the PR that makes a held send loud;
nothing here changes the bound · **Basis:** read at 5ae9849, file:line from that tree.

**What it is.** A link's `PeerWakes.chain` counts the wakes pptmstr orders across it. At
`PEER_WAKE_CHAIN` = 6 (`model.py:3891`, three round trips), the next counted wake is held, not
sent (`store/waking.py:512`). Counted:
- a non-quiet message (`waking.py:226-230`), a decision raised on the link (`:234`);
- a re-wake for unread non-quiet mail (`:322`), a check-in a lead set (`:836`, `:845`).
Not counted: quiet messages, settles and restores, board work.

**What resets it.** Only operator acts on that link (`waking.py:493`, via `_moved`
`:1070-1160`): approving or refusing a call across it, answering a decision on it, an edit, a
pause or lift, a charter edit, or `WakeChainReleased`. A read does not reset it, and a reply
does not. There is no time window. `needs_answer` has no effect. The count is in memory, so a
restart starts every link at 0 (`model.py:4007-4011`).

**How often it tripped.** Not recorded: neither the hold nor its release is written to the
link log (`channels/facts.py` passes `WakeChainReleased` over). The coordinator reported three
this week: two links held overnight, and a third the next morning holding the operator's request.

**Why it trips on healthy work.** Two leads coordinating normally exchange more than three
round trips with no operator act between them.

**The operator's options, each with its wake-loop risk.**
1. *Window per hour*: the chain decays after an hour with no counted wake. Two agents in a
   loop still get up to 6 wakes an hour, forever. Bounded cost, unbounded duration.
2. *Reset on read*: a read is not progress. Two leads that read each other reset each other
   forever, which is the loop the bound exists to stop. Highest risk.
3. *`needs_answer` exempt*: a question always wakes. Two leads asking each other questions
   loop without limit. A narrower form, one exempt question per hold, keeps the bound at
   7 wakes.
4. *Reset on an answer*: a reply carrying `re=` to an open `needs_answer` resets the chain.
   That's progress of a kind, but a question-and-answer loop resets itself the same way.
5. *Keep the bound*, with the held send now loud to the sender (this PR), so neither side
   idles unaware and the sender can ask the operator to release.

**Recommendation.** Option 5 now; if holds still cost work, option 1 at an hour, the only one
whose worst case is a fixed spend.
