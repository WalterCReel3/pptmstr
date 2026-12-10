# A coordinator can check back: designed, held for the operator's cap

**Dated:** 2026-12-10 · **Status:** design only. It is new autonomy, so it waits for the operator
(Lane R item 4) · **Basis:** read at 14e4ea2 and in the bundled CLI 2.1.300; nothing was run.

**The gap.** An unattended coordinator that says "I'll check back later" has nothing to wake it.
Every pptmstr wake comes from another party: a peer's message, the operator, a command ending, a
pause the other member can see.

**What exists, and why none of it is the answer.**
- *A pause check-in* (`pause_link`, `store/waking._check_in_due`): needs a live link to another
  lead, records a "the peer waits" agreement the peer reads and that isn't true, and goes to the
  operator after `PEER_WAKE_CHAIN` (6) wakes.
- *The CLI's `CronCreate`*: in-process and fires in a headless session. But cron's floor is
  1 minute, so 20 minutes would mean parsing cron in the gate. And the turn it starts is the
  CLI's, not one pptmstr opened (`driver.wake`), so the transcript and turn accounting would
  not see it begin.
- *`ScheduleWakeup`*: tied to the `/loop` mode, capped at 3600 s.
- The gate parks all three as unknown, and under AUTONOMOUS they are refused for want of a
  reviewer.

**The smallest design.** One lead-only bus tool, `check_back(at, reason)`, in `REVIEW` like
`pause_link`:
- one pending check-back per session; a new one replaces it;
- refused sooner than 1,200 s after the session's last check-back wake;
- parsed by `checkin.py` as a check-in is;
- the shell sees it due the way `_check_for_due_check_ins` does;
- the store wakes the session with a new `WakeReason.CHECK_BACK` through `driver.wake`, so
  pptmstr opens the turn.
Estimate: code about 90, tests about 50.

**What only the operator can set.** A self-wake lets an unattended session buy its own future
turns, at most 72 a day at a 20-minute floor, with no other party involved. That is spend with
no ceiling but the floor. It needs, from the operator:
1. a cap, as a count per session per day, or an expiry;
2. whether it applies under AUTONOMOUS only, or to every rung (STRICT would park each one).
Building waits on that answer. Recommended: 12 a day per session, AUTONOMOUS only, and the
OPEN WITH YOU pane showing each pending check-back so the operator sees what is scheduled.
