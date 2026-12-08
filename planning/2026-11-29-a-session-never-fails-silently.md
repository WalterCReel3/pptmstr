# A session never fails silently

**Dated:** 2026-11-29 (written 2026-11-30) · **Status:** built in `e9502f8`; the git
findings of 2026-11-30 (board task sf-regress), once a record of their own, are folded
in at the end ("Where each item came from") ·
**Board task:** fb-a-design2 ·
**Sources (relayed):** the brief's group A,
`/home/wreel/Source/coordinator/briefs/pptmstr-coordinator-feedback-2026-11-29.md`, and
its evidence log, `/home/wreel/Source/coordinator/feedback/2026-11-25-coordinator-dogfood.md`.
**Engages:** [`2026-11-29-the-second-dogfood-brief.md`](2026-11-29-the-second-dogfood-brief.md),
[`2026-08-22-an-approval-parked-overnight-is-not-a-wedged-host.md`](2026-08-22-an-approval-parked-overnight-is-not-a-wedged-host.md),
[`2026-08-22-four-items-buy-back-session-time.md`](2026-08-22-four-items-buy-back-session-time.md) (its P1/P2 addendum),
[`2026-10-16-an-answer-wakes-its-asker.md`](2026-10-16-an-answer-wakes-its-asker.md),
[`2026-10-18-building-the-inter-lead-channel.md`](2026-10-18-building-the-inter-lead-channel.md).

Six findings from the coordinator dogfood, one root: **pptmstr knows something went
wrong and the party who needs to know is not told.** A stop is detected and posted
nowhere (A1). A gate abort is logged and its row removed (A2). A dropped prompt is
a log line (A3). A wake is frozen before the read that makes it stale (A4).
"Running" means "not ended" (A5). A resumed conversation is never told its tools
changed (A6).

**Basis key.** Every claim carries one. **run**: executed here and the output read.
**read**: established by reading code or records here; nothing executed.
**relayed**: from the brief, the evidence log or the lead's trace, not checked here.
Symbols are cited, not line numbers. The design sections executed nothing but reads
(`grep`, `sed`, `git log`); what is marked run is a `grep` of the bundled binary, the
probe measurements added on 2026-11-30, and the git history read in the last section.

---

## Corrections to the traces this task was handed

The lead relayed an earlier builder's traces. Each was checked against the tree.
Four need correcting before anyone builds on them.

1. **A1: "nothing can post a system notice on a channel" is half right (read).**
   There is no pptmstr-authored *message*. `channels.facts.MessagePosted` has only
   lead senders, and "authorship stays the sender's" is a stated rule of that
   module. But pptmstr already **tells** a lead link events that no lead wrote:
   `closed_untold` and `lifts_untold_to` are carried on `effects.PeerInboxDelivered`
   (`closed`, `lifted`), persisted as `channels.facts.TellFact`
   (`LinkLeftUntold`/`LinkCloseTold`, `LinkLiftUntold`/`LinkLiftTold`,
   `LinkCheckInTold`), and backed by a wake (`WakeReason.CHECK_IN`, the close's
   wake through `app._still_to_read`). A stop notice belongs in that machinery.
   The design below uses it.
2. **A1: a CLI that exits cleanly mid-turn is reported as an operator's close
   (read).** In `AgentSession.run`, the stream-end path emits
   `AgentFinished(DONE)` whenever `self._failure is None`. It does not check
   `teardown_requested`, although the `CancelledError` arm does. `AgentState.DONE`
   is documented as "the operator closed the session". The SDK transport
   (`subprocess_cli.py`, read in `/home/wreel/Source/pptmstr/.venv`) raises
   `ProcessError` on a non-zero exit, so a crash or an OOM kill should reach the
   `except Exception` arm as FAILED. Whether that error actually propagates
   through the SDK's query reader into `receive_messages` was not traced. A
   **zero** exit nobody asked for reads as DONE, so neither the card nor a stop
   notice could tell it from the operator closing the session.
3. **A2: more of the 2026-08-22 split was built and measured than relayed
   (read).** The lead relayed that only the loud log line and the warn-only drain
   watchdog were built. Both exist: the `LOG.error` in `AgentSession._park`'s
   cancel arm, and `app._check_for_drain_stall` (at `_DRAIN_STALL_S = 30.0`) over `Bridge.drain_stalled_for`. In addition,
   **P1 and P2 were run**, once each, on CLI 2.1.226, with the verdicts recorded
   in the `2026-08-22-four-items-buy-back-session-time.md` addendum:
   - **P1:** no silent fallback at `timeout=604800`. A clamp above 90 s is not
     ruled out.
   - **P2:** "SELF-DETECTS". Every CLI process was gone about 4 s after the host
     was killed, so the watchdog needs no deny arm.

   That removes the reason the split was blocked. Host death ends the CLI, so a
   weekend-scale hook timeout no longer turns a dead host into a nine-day burn.
   The cost that remains is the one the 08-22 record named first: the coupled
   `SUBAGENT_CALL_VETO_S`. `APPROVAL_TIMEOUT_S` is still `6 * 60 * 60` (read).
4. **A2: the abort text is confirmed in the binary.** Basis: run (a `grep` over
   the bundled binary). `claude_agent_sdk/_cli_version.py` says `2.1.300`. The
   bundled `claude` binary contains "hook did not respond before its timeout (host
   client may be unreachable). The tool call was not executed; other configured
   hooks may not have completed." So the steward's model *was* told that its call
   did not run, in the CLI's words. What it was not told is pptmstr's reason, and
   the operator was told nothing at all. The P1/P2 runs were on 2.1.226, so this
   is a version gap (see the probes).

The rest of the traces held as relayed, checked as below.

---

## A1. A session that stops says so on its links

**Cause (read).** Every root stop goes through `AgentFinished`, emitted by
`AgentSession.run` at four points:
- stream end, as DONE or as the standing failure;
- `CancelledError`, as DONE when asked and FAILED when not;
- `except Exception`, as FAILED through `death_reason`;
- the identity check (`SessionIdentityError`).

`channels.facts`' derive arm lists `AgentFinished()` and `StateChanged()` among
the intents that derive nothing. `WakeReason` has `DECISION_ANSWERED`,
`DECISION_DISMISSED`, `COMMAND_ENDED`, `CONCERN_TO_LEAD`, `PEER_MESSAGE` and
`CHECK_IN`, and nothing for a peer stopping. So a peer learns only by polling:
`channels.text` prints "its session is not running in this window" from
`Snapshot.wakeable`, and `pendingtext` prints "not running" from `peer_running`.

A pptmstr restart is a second case with no event at all. The peer simply isn't
in the new window, and no `AgentFinished` is ever emitted for it (read; this
matches the evidence log's "steward not running after the restart", relayed).
On top of that, there is correction 2: a clean exit reads as DONE.

**Reproducing test (`tests/test_peer_stopped.py`):**
1. Store level. Two roots linked; apply `AgentFinished((B, None), FAILED, …,
   error="…")`. Assert:
   - A's `SessionWoken` effects include a `PEER_STOPPED` wake for the link;
   - A's next `read_peer_messages` (`PeerInboxDelivered`) carries the stop, with
     the state and error;
   - a second read carries it no more.

   Red today: no such wake, no such field.
2. A sub-agent's `AgentFinished` (`node_id[1]` not None) orders nothing.
3. A `SessionSettled` for A whose link's other member is absent from the window
   tells A once.
4. Restore. A tell fact written and read back keeps A's "to be told" across a
   restart. This is the `closed_untold` property, and it is tested the same way.
5. Driver, with a fake client whose stream ends with no `ResultMessage` and no
   `teardown_requested`. Assert `AgentFinished(FAILED, error=` names an
   unrequested exit `)`. Red today: DONE.
6. Wiring (STYLE §2). Through the shell frame loop, the wake is actually
   submitted to the pool. The `test_peer_wakes.py` `shell` fixture shows how.

**Fix, proposed.** A stop is a *tell*, modelled on the close's:
- `model.PeerWakes.stopped_untold: frozenset[str]` holds the member sessions still
  to be told the other member stopped. It sits beside a `stopped` record of what
  is told: the state, the error text and when.
- `store/waking.py`: the root `AgentFinished` arm, and `SessionSettled` for a peer
  absent from the window, set it for each live link. The arm orders an uncounted
  system wake (`WakeReason.PEER_STOPPED`), the way resume wakes are uncounted. The
  waker's `PeerInboxRead` clears it.
- `effects.PeerInboxDelivered.stopped`, and the reply text in `channels/text.py`:
  "the lead at the other end of #x stopped at T: <state>, <error>. Anything you
  sent it after T waits until it is resumed."
- `channels/facts.py`: `LinkStopUntold` and `LinkStopTold` in `TellFact`, kept in
  the link's `told` directory for the reason the close's are.
- `waketext.py`: the wake line. `app._still_to_read`: a `PEER_STOPPED` wake is
  owed while the session is still in `stopped_untold`.
- `driver.py`: the stream-end path emits FAILED ("the Claude Code process ended
  the stream without being closed") unless `teardown_requested`. The card's mark
  in the pane is then the FAILED state the card already draws, with the error text
  on the failure obligation. No new UI is needed for "mark its card".

**Alternatives, and why not.**
- *(a) A pptmstr-authored message on the conversation.* It breaks "authorship
  stays the sender's". It needs a sender that is no node, and withdrawal and
  edit rules for it. It also inflates unread counts and `needs_answer`
  accounting.
- *(b) Only fix the card, and let peers poll.* This is the status quo for peers,
  and it is what cost the coordinator.
- *(c) Wake but carry nothing on the read.* The waker reads and finds nothing:
  the stale-wake failure of A4, made on purpose.

**Files:** `pptmstr/model.py`, `pptmstr/store/waking.py`, `pptmstr/effects.py`,
`pptmstr/channels/facts.py`, `pptmstr/channels/text.py`, `pptmstr/waketext.py`,
`pptmstr/app.py` (`_still_to_read`), `pptmstr/driver.py` (`AgentSession.run` stream
end), `tests/test_peer_stopped.py`.

**Must not break:** a link's conversation holds only its two leads' messages. The
stop is never a `MessagePosted`. An operator's close stays DONE.

---

## A2. A call the CLI abandons at the gate reaches the operator

**Cause (read, with relayed pieces marked).**
- `send_to_peer` is in the reviewed set in `gate/tools.py` (`_BUS_PEER`), parked
  by the sender's rung, STRICT included.
- `HookMatcher(..., timeout=APPROVAL_TIMEOUT_S)` is `6 * 60 * 60`.
- On expiry, `_park`'s `except asyncio.CancelledError` logs an ERROR when
  `teardown_requested` is not set. It then emits `ApprovalResolved(approved=False,
  reason=why, from_operator=False)` and re-raises.
- The store's `ApprovalResolved` arm removes the pending row and moves the node to
  THINKING, or keeps the final state. `store/waking.py`'s `ApprovalResolved` arm
  returns nothing when `not from_operator`.

So after six hours the operator's row disappears, `why` lives only in the log, and
the model gets the CLI's text and not pptmstr's. The steward's case fits an
operator who left a strict send parked overnight on 2026-11-25 (relayed). Its
99-hour "running" is A5.

**The 2026-08-22 record, engaged rather than restarted.** Decision 1 is that a park
survives a weekend. It was blocked on host-death detection (now settled by P2:
host death ends the CLI) and on the veto coupling (still open). The veto question
has a reading-derived answer:
- A *gate-parked* call has a closer that cannot be lost. `_park` emits
  `ApprovalResolved` on every exit: the answer, the cancel, and `fail_all_pending`.
- Only a call *in flight after approval* depends on a PostToolUse that might never
  come.

So `SUBAGENT_CALL_VETO_S` can stay six hours for calls in flight while a parked
call holds the veto for as long as it is parked. That answers the record's "first
design question". It is read, not run.

**Reproducing test (`tests/test_park_abandoned.py`):**
1. Driver, with the hook's future cancelled and `teardown_requested` False. Assert
   a `ParkAbandoned(node, pending, waited)` intent is emitted beside the
   `ApprovalResolved`. Red today: none exists.
2. Store. After `ParkAbandoned`, `Snapshot.needs_you` holds an obligation naming
   the tool, the summary and the wait. For `send_to_peer` it says "the message was
   not sent". The obligation clears on the operator's acknowledgement.
3. Wiring. A shell-level test that the obligation is drawn, not just stored.
4. The veto split. A sub-agent parked past `SUBAGENT_CALL_VETO_S` is not failed by
   the silence clock, and one in flight past it is.
5. Teardown (`teardown_requested` True) emits no `ParkAbandoned`.

**Fix, proposed, in two steps that can land apart.**
1. **Loud now:**
   - `intents.ParkAbandoned` and a needs-you obligation in `store/approvals.py`;
   - the driver emits it from `_park`'s unasked cancel;
   - `pendingtext` and `channels/text.py` describe a peer with an unacknowledged
     abandoned call as "unhealthy: a call waited N h at its gate and was dropped"
     (A5 reads this);
   - the sender's own next `read_pending` lists its abandoned sends, so the model
     knows what to resend.
2. **Weekend-scale park:** raise `APPROVAL_TIMEOUT_S` to 72 h (the record's 60–72 h,
   a Friday evening to a Monday morning) after the veto split above and probe P4.
   The cancel is still re-raised, not answered, for the reason `_park`'s comment
   gives.

**Alternatives.**
- *(a) Only raise the timeout.* It hides the abort for longer and leaves it just as
  silent.
- *(b) Answer the cancel with a deny pptmstr writes.* Whether the CLI delivers a
  value from an aborted hook is unmeasured, and `_park`'s comment rejects that for
  stated costs.
- *(c) A per-session "unhealthy" flag in the record.* That is a stored duplicate.
  Health is derived from the abandoned call standing (STYLE, "Derive; do not
  store").

**Measured on CLI 2.1.300: a failed hook fails closed (run, 2026-11-30,
`scripts/verify_hook_timeout.py --suite failopen`; the log was not committed, and what it
showed is quoted here).** Each case ran in a session set up
as pptmstr sets one up: `dontAsk`, no `allowed_tools`, and an in-process server named
`pptmstr`. The operator's settings held no allow rule for Bash or `mcp__` tools.
- If the hook exceeds its timeout, a Bash call and a `mcp__pptmstr__` call both come
  back as `is_error` tool results: "PreToolUse hook did not respond before its timeout
  … The tool call was not executed". No marker or handler fired.
- If the hook raises, the call is denied under `dontAsk`, and no handler fired.
- Both controls, where the hook allowed the call at once, ran.

So, on this CLI, a call abandoned at its hook timeout did not run, and the CLI's
message to its model is true. It also means a model-written `_from` can't reach a
handler through a failed hook. `bus._sender` accepts any well-formed stamp, so that
protection rests on the CLI failing closed, not on the bus. Re-measure when the CLI
changes.

Not measured: an answer that lands in the milliseconds between the CLI's timeout and
the SDK's cancel; an operator interrupt with a call parked; and the CLI being killed
with a call parked.

**Files:** `pptmstr/driver.py` (`_park`, `APPROVAL_TIMEOUT_S`, `SUBAGENT_CALL_VETO_S`
and its veto bookkeeping), `pptmstr/intents.py`, `pptmstr/store/approvals.py`,
`pptmstr/store/__init__.py` (dispatch), `pptmstr/model.py` (obligation),
`pptmstr/pendingtext.py`, `pptmstr/channels/text.py`, `pptmstr/ui/inbox.py` (the
row), `tests/test_park_abandoned.py`.

**Must not break:** pptmstr never denies a parked call the operator could still
answer (I8). The drain watchdog stays warn-only.

**For the operator to run:**
- Re-run `scripts/verify_hook_timeout.py` case `exceeds-short` on CLI 2.1.300, to
  confirm that the abort still arrives as a cancellation of `_park` and that the
  model sees the text quoted above. P1/P2 were on 2.1.226.
- P4: instrument the first real weekend park after step 2.

---

## A3. An operator's message says whether it was delivered

**Cause (read).** `app._send` submits `pool.send(node, text, on_handed=handed)` and
discards the `driver.Sent` it returns. `ui/compose.py` clears `state.replies[selected]`
on the same frame as `send(...)`, before the asyncio thread has done anything.

What happens next depends on the case:

| Case | What the pane shows | Why |
|---|---|---|
| `Sent.DROPPED`, no client (`AgentSession.send`, `SessionPool.send`) | Nothing | A `LOG.warn` and no transcript line |
| `Sent.HELD` behind a notice of pptmstr's (`Outbox`) | Nothing until it goes | `send`'s docstring: "until then nothing is written". At run end, `_drop_held` writes the line, withdraws it and writes "not sent" |
| `Sent.HANDED` | `"> text"`, written by `_send_now` before `client.query` | The CLI then has the text. If the process exits before a turn takes it, nothing in pptmstr says it was never read |

The dc607f5b case (relayed) was a lead whose turn had ended with a background
sub-agent still out. Its CLI transcript has no user entry after 17:44:34, and the
operator saw the message "not showing". That fits DROPPED or HELD (nothing drawn),
not HANDED (a line drawn). Which of the two it was cannot be read from here: the
session logs are read-denied (relayed).

**Reproducing test (`tests/test_prompt_receipts.py`):**
1. Pool with no session. The operator's text comes back to the compose box with
   "not sent: the session is not connected". Red today: the box is empty, and the
   text is in no store or transcript.
2. HELD. A line is drawn at once, marked queued, then marked handed on release.
   Red today: no line while held.
3. HANDED, then the stream ends with no turn started for it. The line is marked
   "handed to the CLI; the session ended before it answered". Red today: no mark.
4. Wiring. A compose `send` through `app._send` against a fake pool that returns
   each `Sent` member reaches the store.

**Fix, proposed.** One receipt per operator prompt, kept on the transcript line,
which is already the prompt's record (`Transcript.withdraw_prompt` exists):
- **queued:** held. Write the line at `send`, not at release.
- **handed:** the client took it.
- **answered:** a `ResultMessage` that `_answers_a_prompt` counts, after it.
- **not delivered:** dropped, or still held or handed-and-unanswered at run end.
  Undelivered text goes back to `state.replies` through an intent the UI thread
  applies (`PromptUndelivered(node, text, why)`), so the operator never retypes it.

The receipt marks pptmstr's own observations. "Seen by the model" is not
observable, and the brief's "seen" is offered as "answered".

**Alternatives.**
- *(a) Don't clear the draft until HANDED.* The draft is per-node UI state on the
  frame thread, and HANDED arrives on the asyncio thread. That needs the same
  intent anyway, and the box looks stuck for a held prompt.
- *(b) Store a `Prompt` record per message in the snapshot.* That duplicates the
  transcript, which STYLE keeps imperative for cost.

**Files:** `pptmstr/driver.py` (`send`, `_offer`, `_deliver`, `_drop_held`,
`_send_now`, run-end bookkeeping in `Outbox`), `pptmstr/transcript.py` (a line
status), `pptmstr/app.py` (`_send`), `pptmstr/intents.py`, `pptmstr/ui/compose.py`,
`pptmstr/ui/transcript_pane.py`, `tests/test_prompt_receipts.py`.

**Must not break:** the `Outbox` rule. A prompt of one author is never handed over
while the other's may still be in the CLI's queue, and a notice of pptmstr's is
never drawn as the operator's.

---

## A4. A wake whose mail was read in the same turn is not delivered

**Cause (read).**
1. `app._hold_wake` waits `WAKE_WINDOW_S = 2.0`.
2. `_send_wakes` checks `_still_to_read` once, then freezes
   `waketext.wake_message(snap, owed)` into `pool.wake` and emits `PeerWakeSent`.
   The store's `PeerWakeSent` arm then clears `pending`.
3. In the driver, `AgentSession.wake` calls `_offer(_Held(Author.PPTMSTR, …))`.
   For a session mid-turn, the text is either held by the `Outbox` or handed with
   `client.query`. A mid-turn query "runs as its own turn" (measured n=2 on CLI
   2.1.226, `2026-10-16-an-answer-wakes-its-asker.md`), so it waits in the CLI's
   queue.
4. A `read_peer_messages` later in the same turn hands the mail over. No pptmstr
   path can retract text already in the CLI's queue, so the next turn opens on a
   wake for mail already read.

`tests/test_peer_wakes.py::test_the_shell_drops_a_peer_wake_whose_mail_was_read_before_it_went`
covers a read *inside* the window, and nothing covers one after it.

**The 2026-10-18 record.** It says "a pending wake clears when the shell sends it".
The fix below keeps that rule unchanged and moves *when the shell sends*. So the
record is amended, not reversed: the shell sends a peer wake only to a session
between turns.

**Reproducing test (`tests/test_wake_mid_turn.py`, with the `test_peer_wakes.py`
shell fixture pattern):**
1. The root is THINKING, a message arrives, and the window passes. Assert no wake
   is submitted (red today: one is). Then the reader calls `read()`, the root goes
   to AWAITING_INPUT, a frame runs, and nothing is sent. `state.wakes` is empty,
   and the store's `pending` is empty.
2. The same, with no read. At AWAITING_INPUT the wake is sent, naming the message
   (no lost wake).
3. SUPERVISING is woken at once, since its turn is over (measured
   ANSWERED-IN-WAIT-LOOP, 08-22).
4. A decision or command wake follows the same rule, and a check-in follows
   `_still_to_read`'s own test.

**Fix, proposed.** In `_send_wakes`, a session whose root is mid-turn (THINKING,
CALLING_TOOL, AWAITING_APPROVAL, RUNNING_TOOL, RATE_LIMITED) keeps its wakes for a
later frame, as SPAWNING does now. `_still_to_read` runs again when the turn ends.
The store needs no change: a read already lets the session's pending wake go
(`PeerInboxRead` → `PeerWakes.without`).

**Alternatives.**
- *(a) Recompose the held text at release in the driver's `Outbox`.* This fixes
  only the Outbox case and not the CLI-queue case, and it reaches the store from
  the asyncio thread.
- *(b) Retract from the CLI's queue.* There is no API for it.
- *(c) Send, and have the wake text say "may already be read".* That costs the turn
  the wake window exists to save.

**Measured on CLI 2.1.300 (run, 2026-11-30, `scripts/verify_mid_turn_query.py`;
the log was not committed, and what it showed is quoted here):** a query sent mid-turn joins the
running turn. The CLI queues it (`queue-operation` enqueue), attaches it to the next
request beside the tool result as "The user sent a new message while you were
working", and removes it from the queue. It gets no turn of its own. In the probe the
model answered only the turn's original instruction, so the injected message was
consumed and never acted on. The probe's two instructions conflicted, so this shows
that an injected message *can* be dropped this way, not how often. The 2.1.226
measurement no longer holds.

So holding a wake mid-turn does give up a mid-turn interjection. It is kept anyway:
a held wake gets a turn of its own, while an injected one can be consumed without
being acted on, and nothing would ever say so. A3 is affected too: a prompt handed
mid-turn is consumed beside a tool result, so being consumed is not evidence that the
prompt was answered.

The CLI also refuses a shell `sleep N`, alone or chained, as a `tool_use_error`
before any approval is asked. A probe that needs a long tool call has to wait some
other way.

**Measured again, CLI 2.1.300: where the prompt lands decides it (run, 2026-11-30,
`verify_mid_turn_query.py --mode last-reply` and `--mode order`, cmd-20261130T154732Z-
ccc5e6ec3c34, logs not committed; what they showed is quoted here).**
- *Handed during a tool call* (`order`): the prompt joins the turn beside the tool
  result, and one ResultMessage comes back. In SDK order, after the hand-over: the tool
  result's UserMessage, then a root AssistantMessage, then the result. No UserMessage
  carries the prompt.
- *Handed during the turn's last reply, when no tool call follows* (`last-reply`): the
  prompt runs as **a turn of its own**. Two ResultMessages and two init frames came back.
  503 text deltas of the same reply were read between the hand-over and the first
  result, and the JSONL records the canary as a prompt (entry 30), answered after it.

So whether a mid-turn prompt joins or gets its own turn is settled by what follows the
hand-over: a tool result means it joined; a result with no tool result between means it
runs next, as its own turn. Assistant text read after the hand-over proves nothing
either way, because in the last-reply case it is the same reply still streaming.

**Measured, CLI 2.1.300: a turn the CLI starts itself behaves the same (run,
2026-11-30, `verify_mid_turn_query.py --mode injected`, cmd-20261130T195428Z-
fe2a4b99b24a, log not committed; what it showed is quoted here).** A
background sub-agent's task-notification started a turn; a prompt was handed just
after that turn's init and before its first tool call. The model then made a tool
call, the prompt was attached to that turn (`queue-operation` enqueue and remove,
`attachment/queued_command`), and exactly **one** result came back, carrying
`origin={"kind":"task-notification", …}`. So the prompt joined the injected turn,
and the only result that ends it is one pptmstr's Outbox used to skip by its origin:
the owed count would have stuck at 1 for good. A result ends the turn in progress
whatever its origin; whether a prompt joined is settled by the same rule as above.
Not measured: a prompt handed between the task-notification and the injected turn's
init.

**Files:** `pptmstr/app.py` (`_send_wakes`), `tests/test_wake_mid_turn.py`, and a
paragraph added to `planning/2026-10-18-building-the-inter-lead-channel.md`.

**Must not break:** a lead with unread non-quiet mail it has not read is woken
eventually, and `_sendable` still agrees with `store.waking._wakeable` (its
docstring says why a disagreement climbs the chain).

**Was for the operator to run, and was run (2026-11-30, measured above):** a mid-turn
`client.query` on CLI 2.1.300. Does it run as its own turn or join the running one? It
depends on where the prompt lands.

---

## A5. A peer's liveness and wake state are visible without its model

**Cause (read).**
- "Running" is `Snapshot.wakeable`: a root not DONE, CANCELLED or FAILED, and not
  recalled.
- `AgentRecord` has `started_at`, `ended_at` and `state_since`, and no
  last-activity time. `state_since` moves only on a state change.
- Wake state is split three ways:
  - `Snapshot.peer_wakes` holds `pending`, `held` and `chain`. Only the tell
    fields survive a restart.
  - The shell holds `state.wakes` and `state.wake_due`.
  - The driver holds the `Outbox`.
- After `PeerWakeSent`, nothing records that a wake was sent.
- `channels/text.py`'s send reply says only "unless a wake on this channel is
  already on its way to them or is held for the operator".

**Reproducing test (`tests/test_liveness.py`):**
1. Apply intents from a node at `now=t1` and `now=t2`. The record's activity time
   is t2, and `read_links` and `read_pending` text names it.
2. A wake sent (`PeerWakeSent` with `covered`) shows as sent at T. A read then
   shows it as delivered, and a dropped one as not sent with the reason.
3. A peer with an abandoned park (A2) or a stop (A1) reads as such, not as
   "running".

All are red today.

**Fix, proposed.**
- `AgentRecord.active_at`, set in the reducer from `now` for intents a node
  originates (state, topic, usage, tool calls). It is a fact, not a derivation, so
  STYLE's rule does not forbid it.
- `PeerWakes.sent: tuple[(session, at)]`, cleared by that session's read. It
  stays run-scoped, as `pending` is.
- `pendingtext.py` and `channels/text.py` print, per peer:
  - the state word with its age ("waiting for input for 3 h", "parked at its
    gate for 40 min");
  - the time of last activity;
  - the wake: ordered / held / sent at T / read;
  - health: A2's abandoned call, A1's stop.

**`ping(channel)` is declined (team decision).** `read_links` and `read_pending`
already answer from pptmstr's snapshot and never from the peer's model, which is
what the brief asks `ping` to do. A second tool over the same facts is STYLE's "a
channel that duplicates a path the model already has". Its name also invites the
model to read it as a message to the peer. The liveness lines above go into
`read_links`, which with a channel argument (it has none today) narrows to one
link. If the operator wants `ping` as a name, it is an alias of that call.

**Files:** `pptmstr/model.py`, `pptmstr/store/__init__.py` (or `store/nodes.py`, the
arm that stamps activity), `pptmstr/store/waking.py` (`PeerWakeSent`, `PeerInboxRead`),
`pptmstr/pendingtext.py`, `pptmstr/channels/text.py`, `pptmstr/bus.py`
(`read_links` argument), `tests/test_liveness.py`.

**Must not break:** the reducer stays pure and total. Activity time comes from
`now`, never a clock read (STYLE §1).

---

## A6. A resumed session is told when pptmstr's tools changed under it

**Cause (read, partly inferred).**
- Every run builds a fresh in-process server from `bus.TOOLS` (`create_sdk_mcp_server`
  in `bus.py`, passed through `mcp_servers=` in `driver.py`'s options) and a new CLI
  process with `resume=`. So pptmstr serves no old schema.
- The bundled 2.1.300 binary has a `deferred_tools_delta` attachment carrying
  `surfacedNames`, `surfacedDefinitions` and `replacedNames`. Basis: run (a `grep`
  of the binary). The replay path reads `replacedNames` only under
  `surfaceLateToolAdditions`, a flag nobody outside can see.
- The evidence (relayed): the old `request_session` text appeared only in the
  coordinator's own transcript, 13 times, from its first tool load.
- pptmstr has no fingerprint of its tools, and a resume carries no notice about
  them (read). The steward also "got no resume notice" (relayed).

Moderate confidence that this is the CLI replaying recorded definitions. It is an
inference, consistent with every observation. The probe below confirmed it.

**Measured (run by the operator, command cmd-20261130T125353Z-0a9c7ccdf099, CLI
2.1.300, `scripts/verify_tool_replay_on_resume.py`; relayed by the lead, and the
output file, not committed, read here):**
- Run 1 loaded `request_session` through `ToolSearch`. `bus.TOOLS` was then
  patched in memory with a marker sentence, and the run-2 server was built from
  the patched table (`build_server` reads the global `TOOLS` at call time).
- Run 2 resumed the same id. Q1: run 2 wrote no `deferred_tools_delta` at all, so
  there was no `replacedNames`.
- Q2: the model's quote of the description before reloading was STALE: the
  original last sentence, no marker.
- Q3: `ToolSearch` with `select:mcp__pptmstr__request_session` in run 2 returned
  only a `tool_reference`, and the quote after it was still STALE.
- No run-2 JSONL entry other than the model's replies carries the marker: the CLI
  never sent the new text to the model.

So on 2.1.300 a resumed session holds the tool definitions recorded at their
first load, and a `ToolSearch` reload does not refresh them. The proposed notice's
instruction ("Call ToolSearch with select:<names>") would not have worked.

**Reproducing test (`tests/test_tool_fingerprint.py`):**
1. `bus.tools_fingerprint()` is stable across calls and changes when any tool's
   name, description or input schema changes. It is pinned against `TOOLS`, not a
   copy.
2. A resume whose session file records a different fingerprint opens with a notice
   naming the tools that changed. An unchanged one opens without it.
3. A session file with no fingerprint (written by an older build) gets the notice
   once.
4. The notice carries the current description and schema of a changed tool.

Red before the fix: the function and the field did not exist.

**Fix, as built (the lead's decision, changed on the measured result).**
- `bus.tools_fingerprint(commandbus.TOOLS)` maps each tool pptmstr defines to a
  digest over its name, description and input schema (`bus.tool_digest`, keys
  sorted), so the notice can name names. Over every tool defined, not only those
  a session is served, so a move of containment or grants is not a tool change.
  `release_task`'s schema is now written as the JSON Schema the SDK already
  expanded its shorthand to; what is announced is unchanged (the pinned digest
  in `tests/test_bus.py` holds).
- `sessionfile.SessionFile.tools` holds the map. `fleetsync.launched` writes it
  at every started run, launch or resume, so a notice is sent once per change.
- On a resume, `driver.tools_change_notice` compares the file's map with the
  tools this session's server registers (`bus.served`). Each changed or new tool
  is named with its **current** description and input schema inline, and the
  notice says the conversation's copy is out of date and that `ToolSearch` does
  not refresh it. A tool the file records and this build no longer defines is
  named as removed. It is joined to `mode_change_notice` under one
  `PPTMSTR_SAYS`, so a resume still opens with at most one notice turn.
- A file with no `tools` key (an older build) gets the names alone, in one line
  saying their definitions may have changed. Inlining the whole table would be
  some 60 KB. No file at all (a conversation pptmstr never ran, or `--fake`)
  gets nothing.
- An unchanged resume opens byte-for-byte as before.
- `app._launch` hands the file's answer in (`recorded_tools(recorded)`), since it
  is the one place a resume reads the file.

**Ratified by the operator, 2026-11-30, twice.** In this session's pane
(dq-74114bbae294, which asked them to ratify the inline notice over a ToolSearch
instruction or a fresh session): "Yes, this is fine." Then in the coordinator's pane,
relayed in c-50c4675d9527, choosing between (a) the inline notice and (b) starting a
fresh session: "(a) is the right choice." (b) is declined because it loses the
conversation.

**Measured, CLI 2.1.300: the replayed schema does not gate the call (run,
2026-11-30, `scripts/verify_tool_replay_on_resume.py --mode schema`; log not
committed, what it showed is quoted here).** Between run 1 and the
resume, `why_blocked` was given a new `probe_marker: string` argument in memory, in
one case optional and in the other also required. Asked to pass it, the resumed
model did, and both cases came back ACCEPTED: the handler received `probe_marker`
with the value sent, the SDK's validator ran against the new schema and refused
nothing, and the gate's stamp keys arrived as usual. So the CLI checks nothing
against the definitions it replays, and the inline schema in the notice can be used
as written.

Not measured: whether the notice survives compaction while the replayed definitions
stay (rv-sf-a6, inferred); whether a notice whose own turn errors stays in the CLI's
transcript.

**Alternatives.**
- *(a) A notice on every resume.* It costs nothing to build, but it is noise on
  every unchanged resume, and the model learns to skip it.
- *(b) Version the tool names.* That breaks gate classification (`gate/tools.py`
  spells them), the prompts and the metrics.
- *(c) Start fresh instead of resuming.* The probe made this the only option that
  gets the CLI's own tool definitions refreshed. It was still not taken: it loses
  the conversation, which is what resume exists to keep. Carrying the text in the
  notice keeps the conversation.
- *(d) Rely on the CLI's `replacedNames`.* It is behind a latch, and the probe
  measured no `deferred_tools_delta` on the resume at all.

**Files:** `pptmstr/bus.py`, `pptmstr/sessionfile.py`, `pptmstr/fleetsync.py`,
`pptmstr/driver.py` (resume opening), `pptmstr/app.py` (one kwarg, approved by the
lead), `tests/test_tool_fingerprint.py`.

**Must not break:** no tool is renamed, and nothing in `gate/tools.py`'s
classification changes. A resume whose tools are unchanged opens exactly as it
does now.

**Not measured:** whether the CLI accepts a call that uses a parameter only the
new schema has, given the stale definition it replays. The notice tells the model
the new schema; whether the CLI validates the call against the old one first is
unknown, and nothing here assumes either.

---

## Files shared between items, and the order

| File | A1 | A2 | A3 | A4 | A5 | A6 |
|---|---|---|---|---|---|---|
| `pptmstr/driver.py` | stream end | `_park`, timeouts, veto | send/Outbox | | | resume notice |
| `pptmstr/app.py` | `_still_to_read` | | `_send` | `_send_wakes` | | |
| `pptmstr/model.py` | `PeerWakes` | obligation | | | `active_at`, `PeerWakes.sent` | |
| `pptmstr/store/waking.py` | stop tell | | | | wake sent/read | |
| `pptmstr/intents.py` | | `ParkAbandoned` | `PromptUndelivered` | | | |
| `pptmstr/channels/text.py` | read reply | health | | | liveness | |
| `pptmstr/pendingtext.py` | | health | | | liveness | |
| `pptmstr/bus.py` | | | | | `read_links` arg | fingerprint |

**Order (team decision):**
1. A4 first. It touches `app.py` alone and has the clearest test.
2. A1 and A2 next. They share `driver.py` in different functions, so give them
   `depends_on`, not concurrent claims: board touches match exact paths, and two
   holders of `driver.py` are not ordered by it.
3. A5 after A1 and A2, since it prints their facts.
4. A3 and A6 last. Both are in `driver.py`, and A6 needs the operator's probe
   first.

## Where each item came from (git, run, 2026-11-30)

The operator asked whether A1-A6 are a regression. **No item is a regression in the
strict sense.** Every core mechanism was already in the tree at `a28f951` (the last
merged HEAD, Fri Nov 20 13:13:31 2026 -0500, the merge of PR #24), most since August
or October. The round's first commit,
`807c4e1`, **widened** A2 (more calls that always park), widened A3 and A4 (the `Outbox`
adds a held state that is silent), and **added the surface that made A5 misleading**
(the per-peer "running" sentence). Nothing committed after the dogfood can have caused
what the dogfood saw.

**Method.** Read-only git: `show`, `log -S`, `log -L`, `blame`, and `grep` over `git
show` output; each commit below can be found again from the symbol named. Committed
history only, through `27f07bb`; the uncommitted `pptmstr/app.py` edits (another task's
A4 work) are not covered. **Every "now", "none" and "unchanged since" below is as of
`27f07bb`.** The build that answers A1-A6 is `e9502f8` (2026-11-30), after it, and
where it changed a fact below the item says so.

**The timeline that bounds every answer.** The dogfood ran from 2026-11-25 to
2026-11-29 (relayed from the second dogfood brief: the V2 coordinator lead, session
c175352d, run 2026-11-25 to 2026-11-29). The source is in-tree, at line 7 of
`planning/2026-11-29-the-second-dogfood-brief.md` as of commit `6a7cf6a`, and it is
relayed from that brief.
- **`a28f951` and before:** merged before the dogfood (`a28f951` is an ancestor of
  `27f07bb`).
- **`4100346`..`e685207`:** fourteen commits (`807c4e1` is the second) with the
  identical timestamp 11-29 22:28.
  This is the round's work, committed in one batch after the dogfood had run on it
  uncommitted, so git cannot say which build the dogfood ran. The brief ties at least
  one piece to the run window: "op-nomemory (implementation in `807c4e1`...) decided by
  the operator on 2026-11-25" (brief line 264, relayed; the brief's own line 7 is the
  source of the dogfood dates).
- **`c4a6534`..`27f07bb`:** `c4a6534` is stamped 11-29 22:32 and `27f07bb` 11-30 07:24.
  They were written in answer to the brief. That includes mode restarts
  (`c4a6534`, `4f7155a`, `53e2d13`, `2d14012`) and the double-announce fix (`1363106`).
  None can have caused an observation from the dogfood; they can only change future
  frequency.

**The coordinator's check, confirmed.** At `a28f951`, `send_to_peer` was already
reviewed (`_BUS_PEER`, in `gate/tools.py`), and `WAKE_WINDOW_S`, `_send_wakes` and
`_still_to_read` existed in `app.py`. The comment above `_BUS_PEER`'s place in the
reviewed set read: "a lead on a reviewed rung parks its send here whatever rung the
other lead is on".

### A1 origin: present since links existed

- **At `a28f951`: yes.** A stream end with no failure emits DONE without checking
  `teardown_requested` (DONE line `6919662`, 2026-08-15; first `d6f0c96`, 2026-08-09).
  `WakeReason` had no stop member then and had none at `27f07bb`; the one member added
  between was `CHECK_IN` (`807c4e1`). `e9502f8`, which builds A1, then added
  `PEER_STOPPED`. Peer links, the precondition for a peer to need telling,
  arrived in `720b406` (2026-10-18).
- **After:** not widened. `807c4e1` added the polled sentence "its session is not
  running in this window" (`channels/text.py`), a partial mitigation, and no stop
  notice. Requested sessions (`807c4e1`) add linked peers, so more links on which a
  stop can go untold. Mode restarts take a peer out of the window briefly, but they
  post-date the dogfood. Git cannot measure a rate.

### A2 origin: old gap, widened by five tools

- **At `a28f951`: all of it.** The 6 h hook timeout (`6141639`, 2026-08-09; the veto
  coupling `SUBAGENT_CALL_VETO_S = APPROVAL_TIMEOUT_S` in `ece619a`, 2026-08-16), the
  cancel arm that only logs (`3699a68`, 2026-08-22), the `ApprovalResolved(from_operator=
  False)` that clears the row (`91d4426`, 2026-10-20), and `send_to_peer` in the reviewed
  set (`720b406`, 2026-10-18).
- **After: widened by `807c4e1`.** `publish_contract`, `forward_contract` and
  `pause_link` joined `REVIEW`; `read_contract` with `into` is classified with
  `_BUS_PEER`; `request_session` is `REQUIRE_APPROVAL` ahead of every rung, AUTONOMOUS
  included. Each can sit 6 h and be abandoned the same silent way. `_park`'s cancel arm
  was untouched through `27f07bb`; `e9502f8` then made the abandonment a row, through
  `intents.ParkAbandoned` (A2). The steward parking `send_to_peer` at STRICT is the
  2026-10-18 rule, unchanged; the steward role and requested sessions are new. Long unattended
  sessions (`807c4e1`, `cdc0147`) make an overnight park likelier, which git cannot
  measure.
- **A comment that disagrees with its code.** At `a28f951` `_park`'s cancel arm says
  "The reason reaches the operator's queue and the log, not the model". `3699a68`
  wrote that comment and the `LOG.error` together. The reason reaches the log; in the
  queue the store's `ApprovalResolved` arm removes the row (read, in A2 above),
  so the reason reaches it only as the row going away. The comment overstated the code
  the day it was written.

### A3 origin: DROPPED is August's, HELD is new

- **At `a28f951`: the DROPPED case.** With no client, `send` logs "cannot send: session
  is not connected" and returns False; `app._send` draws nothing and the compose box is
  cleared on the same frame (both `d6f0c96`, 2026-08-09).
- **After: widened by `807c4e1`.** It added `Outbox`, `Sent.HELD`, `Sent.DROPPED` and
  `_drop_held`; a prompt held behind a pptmstr notice writes nothing "until then", a new
  silent state. `app._send` went from `if await pool.send(node, text): state.last_sent[
  ...] = text` to `await pool.send(node, text, on_handed=handed)`, discarding the result.
  HELD can occur only while a pptmstr notice is in the CLI's queue (a wake, a check-in
  new in `807c4e1`, or a restart notice from `4f7155a`, post-dogfood), so more wakes
  mean more held prompts.
- The dc607f5b observation fits DROPPED or HELD (11-29 record, relayed). Git cannot say
  which.

### A4 origin: October's, made worse

- **At `a28f951`: yes.** `_send_wakes` and `WAKE_WINDOW_S` came in `32fb3d3`
  (2026-10-16); peer wakes, `_still_to_read` and "sent means handed to the pool" in
  `91d4426` (2026-10-20). `_send_wakes` itself was unchanged since `ae8b1d0`
  (2026-11-07) through `27f07bb`; `e9502f8` then changed `app.py` to hold a wake
  while its session is mid-turn (`_MID_TURN`, A4).
- **After: widened by `807c4e1`.** Before it, `AgentSession.wake` called
  `await client.query(text)` directly. Now it goes through the `Outbox`: `sent = await
  self._offer(_Held(Author.PPTMSTR, lambda: self._wake_now(text), None))`, then `return
  sent is not Sent.DROPPED`, so frozen text can be held past a turn and handed later,
  and a held wake counts as sent. `CHECK_IN` wakes and requested sessions add volume;
  the rate is not measurable from git.

### A5 origin: the fact is old, the word is this round's

- **At `a28f951`: the facts only.** `Snapshot.wakeable` (`fbb612e`, 2026-10-25) and
  `AgentRecord.state_since` with no activity time (`2a8efa7`, 2026-08-10). A lead was
  told nothing per peer about liveness; the send reply said only "If their session is
  running, pptmstr wakes that lead..." (`91d4426`).
- **After: introduced by `807c4e1`.** The first per-peer "its session is running in this
  window", equating running with `wakeable`, and `pendingtext.py` (`read_pending`), both
  new there. The 99-hour "running" the steward showed was read through a surface this
  round added. **The missing fact is old; the misleading word is a regression in what a
  lead is told.**

### A6 origin: old gap, exposed by frequent tool edits

- **At `a28f951`: yes.** A fresh in-process server per run (`create_sdk_mcp_server`,
  `eccaa24`, 2026-08-12) with `resume=` (`d8f1dcd`, 2026-09-01), and no tool
  fingerprint: no commit through `27f07bb` had one. `e9502f8` added
  `bus.tools_fingerprint` (A6).
- **After:** no mechanism change. The trigger is a tool's text changing between runs:
  `807c4e1` added `request_session` and other tools (0 mentions at `a28f951`), and
  `c7b0fbb` and `d8046b7` changed `bus.py` descriptions. The coordinator saw the old
  `request_session` text 13 times (relayed); `c7b0fbb` (11-29 23:45) post-dates the
  run, so the text it saw was a pre-commit edit that git cannot show. Mode restarts
  resume too, but `bus.TOOLS` is identical within one process, so **a restart alone does
  not trigger A6** (read).

### The examples the operator named

| Example | Finding | Basis |
|---|---|---|
| Steward parks `send_to_peer` at STRICT | The 2026-10-18 rule (`720b406`), present at `a28f951`. The steward role is new (`807c4e1`, `templates.py`). | run |
| Requested sessions | New in `807c4e1`. `request_session` always parks (`classify.py`), which widens A2; its links widen A1 and A4. | run |
| Long unattended sessions | Raise the odds of A2 (overnight park) and A5 (a long stale "running"). | not settleable by git |
| Mode restarts | All post-dogfood, so they cause nothing observed. Going forward a restart notice can hold prompts (A3) and briefly drop a peer from the window (A1). They do not trigger A6. | run (dates), read (effect) |
| Double announce (fixed in `1363106`) | **Pre-existing at `a28f951`**: `pool._admit` called `session.announce()` and `run` called `self.announce()` unguarded (`on_announced` dates from `91d4426`), duplicating emissions. Not one of A1-A6's mechanisms; git shows no link to them. | run |

## Verification boundary

**Executed:**
- reads of the tree with `grep` and `sed`;
- `grep` over the bundled CLI binary at
  `/home/wreel/Source/pptmstr/.venv/lib/python3.11/site-packages/claude_agent_sdk/_bundled/claude`
  for the abort text and the `deferred_tools_delta` and `replacedNames` paths;
- the git reads of the last section.

**Not run:**
- any test when this was designed (none existed; each is specified above, and
  `e9502f8` added them, which this record does not claim to have run);
- the live CLI probes still listed under "For the operator to run": A2's 2.1.300 abort
  re-run (`exceeds-short`) and P4. A4's mid-turn query and A6's transcript and
  ToolSearch check were run on CLI 2.1.300 on 2026-11-30 (A4 and A6 above);
- whether a non-zero CLI exit's `ProcessError` reaches `AgentSession.run` through the
  SDK's query reader;
- the session logs behind the evidence, which are read-denied to this sandbox;
- which uncommitted build the dogfood ran between 11-25 and 11-29, which git has no
  record of;
- frequencies: "more frequent" above means more exposure in code, not a measured rate.
