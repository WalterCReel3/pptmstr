# Where the silent failures came from

**Dated:** 2026-11-30 · **Status:** a record of findings; nothing to build ·
**Board task:** sf-regress ·
**Engages:** [`2026-11-29-a-session-never-fails-silently.md`](2026-11-29-a-session-never-fails-silently.md)
(the mechanisms A1–A6), [`2026-11-29-the-second-dogfood-brief.md`](2026-11-29-the-second-dogfood-brief.md).

The operator asked whether A1–A6 are a regression. **Short answer: no item is a
regression in the strict sense.** Every core mechanism was already in the tree at
`a28f951` (the last merged HEAD, 2026-11-20), most since August or October. This
round's first commit, `807c4e1`, did three things:

- it **widened** A2 (more calls that always park);
- it widened A3 and A4 (the `Outbox` adds a held state that is silent);
- it **added the surface that made A5 misleading**: the per-peer "running" sentence.

All of that is listed per item below. Nothing committed after the dogfood ended can
have caused what the dogfood saw. Mode restarts and the double-announce fix are in
that group.

**Basis.** Everything marked **run** was established by read-only git (`show`,
`log -S`, `log -L`, `blame`, `grep` over `git show` output), and the output is
quoted. Anything not settled by git is marked as such. This record covers committed
history only, through `27f07bb`. The working tree has uncommitted edits to
`pptmstr/app.py` (another task's A4 work), and those are not part of what is read here.

---

## The timeline that bounds every answer (run)

```
$ git log -1 --format='%h %ad %s' a28f951
a28f951 Fri Nov 20 13:13:31 2026 -0500 Merge pull request #24 ...
$ git merge-base --is-ancestor a28f951 HEAD && echo ancestor
ancestor
$ git log --reverse --format='%h A:%ad C:%cd %s' --date=format:'%m-%d %H:%M' a28f951..HEAD
4100346 A:11-29 22:28 C:11-29 22:28 The coordinator round's designs are recorded ...
807c4e1 A:11-29 22:28 C:11-29 22:28 Leads can run granted commands, keep contracts and pauses on links, ...
   ... (12 more, every one A:11-29 22:28) ...
e685207 A:11-29 22:28 C:11-29 22:28 Older planning records say what this round built and measured
c4a6534 A:11-29 22:32 ...
   ...
27f07bb A:11-30 07:24 ...
```

The dogfood ran from 2026-11-25 to 2026-11-29. The source for that is in-tree, but
it is relayed from the brief:

```
$ git grep -n ... 6a7cf6a -- 'planning/2026-11-29*'
planning/2026-11-29-the-second-dogfood-brief.md:7:  (from the V2 coordinator lead, session c175352d, run 2026-11-25 to 2026-11-29);
```

This gives three periods.

- **`a28f951` and before.** This code was merged before the dogfood.
- **`4100346`..`e685207`.** Fourteen commits carry the identical timestamp
  11-29 22:28. This is the round's work, committed in one batch after the dogfood
  had run on it uncommitted. Git cannot say exactly which build the dogfood ran.
  The in-tree record ties at least one piece of it to the run window: "op-nomemory
  (implementation in `807c4e1`…) decided by the operator on 2026-11-25" (brief
  line 264, relayed).
- **`c4a6534`..`27f07bb`.** These commits were written in answer to the brief. That
  includes mode restarts (`c4a6534`, `4f7155a`, `53e2d13`, `2d14012`) and the
  double-announce fix (`1363106`). **None of them can have caused an observation
  from the dogfood.** They can only change future frequency.

---

## Confirming the coordinator's check (run)

At `a28f951`, `send_to_peer` was already reviewed, and `WAKE_WINDOW_S` and
`_send_wakes` existed. Confirmed:

```
$ git show a28f951:pptmstr/gate/tools.py | grep -n _BUS_PEER
29:_BUS_PEER = f"mcp__{_BUS_SERVER}__send_to_peer"
139:        _BUS_PEER,
$ git show a28f951:pptmstr/app.py | grep -n "WAKE_WINDOW_S\|def _send_wakes\|def _still_to_read"
1139:WAKE_WINDOW_S = 2.0
1162:def _send_wakes(state: AppState) -> None:
1301:def _still_to_read(snap: Snapshot, wake: effects.SessionWoken) -> bool:
```

Line 139 is inside the reviewed set. At `a28f951` the comment directly above it reads:
"a lead on a reviewed rung parks its send here whatever rung the other lead is on".

---

## A1. A stop is posted nowhere

| Question | Answer | Commit |
|---|---|---|
| Existed at `a28f951`? | **Yes.** A stream end with no failure emits DONE without checking `teardown_requested`. `WakeReason` has no stop member. | DONE line `6919662` (2026-08-15), first `d6f0c96` (2026-08-09) |
| Introduced or widened after? | Not widened. `807c4e1` *added* the polled sentence "its session is not running in this window" (a partial mitigation). It did not add a stop notice. | `807c4e1` |
| More frequent this round? | Mode restarts end a run and start one, so each one briefly takes a peer out of the window. But those commits post-date the dogfood. Requested sessions (`807c4e1`) add linked peers, so there are more links on which a stop can go untold. Git cannot measure the rate. | `53e2d13`, `807c4e1` |

Evidence (run):

```
$ git blame --date=short -L 4059,4062 pptmstr/driver.py
69196620 (Walter Reel 2026-08-15 4059)                 if failure is not None:
69196620 (Walter Reel 2026-08-15 4060)                     self.bridge.emit(failure)
69196620 (Walter Reel 2026-08-15 4061)                 else:
69196620 (Walter Reel 2026-08-15 4062)                     self.bridge.emit(AgentFinished(self.node_id, AgentState.DONE, time.monotonic()))
$ git log --reverse -S'AgentFinished(self.node_id, AgentState.DONE, time.monotonic())' -- pptmstr/driver.py
d6f0c96 2026-08-09 Sessions are conversations, and can be started from the UI
```

`WakeReason` at `a28f951` compared with HEAD. The only addition is `CHECK_IN`, and
neither one has a stop member:

```
a28f951: DECISION_ANSWERED, DECISION_DISMISSED, COMMAND_ENDED, CONCERN_TO_LEAD, PEER_MESSAGE
HEAD:    ... the same ..., CHECK_IN = "check-in due"
$ git log -S'CHECK_IN' -- pptmstr/effects.py
807c4e1 2026-11-29 Leads can run granted commands, ...
```

```
$ git blame --date=short -L 885,889 pptmstr/channels/text.py
807c4e1d (Walter Reel 2026-11-29 886)             "its session is running in this window"
807c4e1d (Walter Reel 2026-11-29 887)             if snap.wakeable(peer)
807c4e1d (Walter Reel 2026-11-29 888)             else "its session is not running in this window"
```

Peer links, the precondition for a peer to need telling, arrived on 2026-10-18 in
`720b406` (see A2). **Verdict: present since links existed. Not a regression.**

---

## A2. A gate abort is logged, and its row is removed

| Question | Answer | Commit |
|---|---|---|
| Existed at `a28f951`? | **Yes, all of it.** It has a 6 h hook timeout, a cancel arm that only logs, an `ApprovalResolved(from_operator=False)` that clears the row, and `send_to_peer` in the reviewed set. | timeout `6141639` (2026-08-09). Loud log `3699a68` (2026-08-22). `from_operator=False` arm `91d4426` (2026-10-20). `_BUS_PEER` reviewed `720b406` (2026-10-18). |
| Introduced or widened after? | **Widened by `807c4e1`.** Five more tools now park. `publish_contract`, `forward_contract` and `pause_link` joined `REVIEW`, and `read_contract` with `into` is classified with `_BUS_PEER`. `request_session` is `REQUIRE_APPROVAL` ahead of every rung, AUTONOMOUS included. Each is a call that can sit 6 h and be abandoned the same silent way. `_park`'s cancel arm itself is unchanged. | `807c4e1` |
| More frequent this round? | Yes in exposure (above). The steward parking `send_to_peer` at STRICT is the 2026-10-18 rule, unchanged since. The steward role and requested sessions are new in `807c4e1`. Long unattended sessions (`807c4e1`/`cdc0147`) make an overnight park likelier. That is operational, and git cannot measure it. | `807c4e1` |

Evidence (run):

```
$ git log --reverse -S'APPROVAL_TIMEOUT_S = 6 * 60 * 60' -- pptmstr/driver.py
6141639 2026-08-09 One real agent over ClaudeSDKClient
$ git show 6141639:pptmstr/driver.py | grep -n APPROVAL_TIMEOUT_S
66:APPROVAL_TIMEOUT_S = 6 * 60 * 60
407:                "PreToolUse": [HookMatcher(hooks=[self._pre_tool_use], timeout=APPROVAL_TIMEOUT_S)],
$ git log --reverse -S'SUBAGENT_CALL_VETO_S = APPROVAL_TIMEOUT_S' -- pptmstr/driver.py
ece619a 2026-08-16 A sub-agent stays live for as long as its tool call does
$ git log --reverse -S'the CLI aborted' -- pptmstr/driver.py
3699a68 2026-08-22 A gate that has stopped answering does not read as one still thinking
$ git log --reverse -S'reason=why, from_operator=False' -- pptmstr/driver.py
91d4426 2026-10-20 A peer message wakes its recipient, and what nobody answers reaches the operator
$ git log --reverse -S'_BUS_PEER = '
720b406 2026-10-18 Two leads can be linked from the window and exchange messages over the link, ...
$ git log --format='%h' -L '/    async def _park(/,+90:pptmstr/driver.py' a28f951..HEAD
807c4e1   (diff: adds `measured` and `request_session` resolution; the cancel arm is untouched)
$ git blame --date=short -L 426,428 pptmstr/gate/classify.py
807c4e1d (Walter Reel 2026-11-29 427)     if tool_name == SESSION_REQUEST_TOOL:
807c4e1d (Walter Reel 2026-11-29 428)         return Disposition.REQUIRE_APPROVAL
$ git diff a28f951 HEAD -- pptmstr/gate/tools.py   (additions to REVIEW, excerpt)
+        _BUS_PUBLISH_CONTRACT,
+        _BUS_FORWARD_CONTRACT,
+        _BUS_PAUSE,
```

At `a28f951`, `_park`'s cancel arm carries a comment that disagrees with its code
(run, `git show a28f951:pptmstr/driver.py`): "The reason reaches the operator's queue
and the log, not the model". `3699a68` introduced both that comment and the
`LOG.error`. The reason does reach the log. In the queue, the store's
`ApprovalResolved` arm removes the row (read in the 11-29 record). So the reason
reaches the queue only as the row going away. The comment overstates what the code
did on the day it was written, and it is still there. **Verdict: not a regression.
It is an old gap that this round widened by giving five more tools the same exit.**

---

## A3. A dropped prompt is a log line

| Question | Answer | Commit |
|---|---|---|
| Existed at `a28f951`? | **Yes, the DROPPED case.** With no client, `send` logs "cannot send: session is not connected" and returns False. `app._send` draws nothing. The compose box is cleared on the same frame. | drop `d6f0c96` (2026-08-09). Compose clear `d6f0c96` (2026-08-09). |
| Introduced or widened after? | **Widened by `807c4e1`.** It added `Outbox`, `Sent.HELD` and `_drop_held`. A prompt held behind a pptmstr notice writes nothing "until then", and that is a new silent state. `app._send` also stopped looking at the return value. | `807c4e1` |
| More frequent this round? | The HELD state can only occur when a pptmstr notice is in the CLI's queue: a wake, a check-in (new in `807c4e1`) or a restart notice (`4f7155a`, post-dogfood). More wakes therefore mean more held operator prompts. | `807c4e1`, `4f7155a` |

Evidence (run):

```
$ git log --reverse -S'cannot send: session is not connected' -- pptmstr
d6f0c96 2026-08-09 Sessions are conversations, and can be started from the UI
$ git log --reverse -S'state.replies[selected] = ""'
d6f0c96 2026-08-09 Sessions are conversations, and can be started from the UI
$ git log -S'class Outbox' -- pptmstr/driver.py
807c4e1 2026-11-29
$ git log --reverse -S'Sent.DROPPED' -- pptmstr     → 807c4e1
$ git log --reverse -S'def _drop_held' -- pptmstr   → 807c4e1
$ git log -L '/^def _send(/,+40:pptmstr/app.py' a28f951..HEAD
807c4e1 2026-11-29 ...
```

`app._send` at `a28f951`: `if await pool.send(node, text): state.last_sent[...] = text`.
At HEAD: `await pool.send(node, text, on_handed=handed)`, so the result is discarded.
HEAD's `AgentSession.send` docstring, from `807c4e1`, reads: "returns ``Sent.HELD``
and goes, line and all, once that notice's turn has ended; until then nothing is
written."

**Verdict: the DROPPED case is not a regression (August). The HELD case is new in
`807c4e1`.** Of the two, the dc607f5b observation fits DROPPED or HELD (11-29
record, relayed). Git cannot say which one it was.

---

## A4. A wake is frozen before the read that makes it stale

| Question | Answer | Commit |
|---|---|---|
| Existed at `a28f951`? | **Yes.** `_send_wakes` checks `_still_to_read` once and freezes the text. `AgentSession.wake` then calls `client.query`, mid-turn or not. | `_send_wakes` and `WAKE_WINDOW_S` `32fb3d3` (2026-10-16). Peer wakes and `_still_to_read` `91d4426` (2026-10-20). "Sent means handed to the pool" `91d4426`. |
| Introduced or widened after? | **Widened by `807c4e1`.** `wake` now goes through the `Outbox`, so frozen text can be *held* past a turn and handed later. It returns `sent is not Sent.DROPPED`, so a held wake counts as sent. `_send_wakes` itself is unchanged since `ae8b1d0` (2026-11-07). | `807c4e1` |
| More frequent this round? | Yes in volume. `807c4e1` added `CHECK_IN` wakes and requested sessions (more links, more peer mail). The rate is not measurable from git. | `807c4e1` |

Evidence (run):

```
$ git log --reverse -S'WAKE_WINDOW_S = 2.0' -- pptmstr     → 32fb3d3 2026-10-16
$ git log --reverse -S'def _send_wakes' -- pptmstr         → 32fb3d3 2026-10-16
$ git log --reverse -S'def _still_to_read' -- pptmstr      → 91d4426 2026-10-20
$ git log -L ':_send_wakes:pptmstr/app.py' a28f951..HEAD   → (no commits)
$ git log -L ':_send_wakes:pptmstr/app.py'
ae8b1d0 2026-11-07 / 91d4426 2026-10-20 / 32fb3d3 2026-10-16
$ git log -L '/    async def wake(self, text: str)/,+25:pptmstr/driver.py' a28f951..HEAD
807c4e1 2026-11-29 ...
```

At HEAD (`807c4e1`):
`sent = await self._offer(_Held(Author.PPTMSTR, lambda: self._wake_now(text), None))`,
then `return sent is not Sent.DROPPED`. At `a28f951`, `await client.query(text)` was
direct.

**Verdict: not a regression in origin (October). This round made it worse.**

---

## A5. "Running" means "not ended"

| Question | Answer | Commit |
|---|---|---|
| Existed at `a28f951`? | **Yes for the facts.** `Snapshot.wakeable` exists, and `AgentRecord` has `state_since` and no activity time. **No for the sentence.** At `a28f951` a lead was told nothing per peer about liveness. It got only the conditional "If their session is running, pptmstr wakes that lead…". | `wakeable` `fbb612e` (2026-10-25). `state_since` `2a8efa7` (2026-08-10). Send-reply text `91d4426`. |
| Introduced or widened after? | **Introduced by `807c4e1`.** It is the first per-peer "its session is running in this window", and it equates running with `wakeable`. `pendingtext.py` (`read_pending`) is new in the same commit. The 99-hour "running" the steward showed was read through a surface this round added. | `807c4e1` |
| More frequent this round? | Long unattended sessions make a long "running" with no activity likelier. That is not measurable from git. | n/a |

Evidence (run):

```
$ git log --reverse -S'def wakeable' -- pptmstr     → fbb612e 2026-10-25
$ git log --reverse -S'state_since:' -- pptmstr      → 2a8efa7 2026-08-10
$ git log --reverse -S'its session is not running in this window' -- pptmstr
807c4e1 2026-11-29 Leads can run granted commands, ...
$ git show a28f951:pptmstr/pendingtext.py → no pendingtext at a28f951
$ git log --diff-filter=A -- pptmstr/pendingtext.py → 807c4e1 2026-11-29
```

**Verdict: the missing fact is old. The misleading word is this round's, and that
part is a regression in what a lead is told.** Before `807c4e1`, a lead was not told
"running" at all.

---

## A6. A resumed session is not told that its tools changed

| Question | Answer | Commit |
|---|---|---|
| Existed at `a28f951`? | **Yes.** Each run gets a fresh in-process server with `resume=`, and there is no tool fingerprint. | `create_sdk_mcp_server` `eccaa24` (2026-08-12). `resume=self.resume` `d8f1dcd` (2026-09-01). `tools_fingerprint`: no commit ever. |
| Introduced or widened after? | No mechanism change. The *trigger* is a tool's text changing between runs. `807c4e1` added `request_session` and other tools, and `c7b0fbb` and `d8046b7` changed `bus.py` descriptions. | `807c4e1`, `c7b0fbb`, `d8046b7` |
| More frequent this round? | The round changed `bus.py` three times. Every change is a new chance for a resumed session to hold stale text. Mode restarts resume too, but within one process `bus.TOOLS` is identical, so **a restart alone does not trigger A6** (read). | — |

Evidence (run):

```
$ git log --reverse -S'create_sdk_mcp_server' -- pptmstr  → eccaa24 2026-08-12
$ git log --reverse -S'resume=self.resume' -- pptmstr     → d8f1dcd 2026-09-01
$ git log -S'tools_fingerprint' -- pptmstr                → (nothing)
$ git show a28f951:pptmstr/bus.py | grep -c request_session → 0
$ git log a28f951..HEAD -- pptmstr/bus.py
c7b0fbb ... request_session's descriptions say what this build does ...
d8046b7 ...
807c4e1 ...
```

The coordinator saw the old `request_session` text 13 times (relayed). `c7b0fbb`
(11-29 23:45) post-dates the run, so the text change it saw was a pre-commit edit
during the run. Git cannot show that edit. **Verdict: not a regression. It is an old
gap that this round's frequent tool edits exposed.**

---

## The examples the operator named

| Example | Finding | Basis |
|---|---|---|
| Steward parks `send_to_peer` at STRICT | This is the 2026-10-18 rule (`720b406`), present at `a28f951`. The steward role is new (`807c4e1`, `templates.py`). | run |
| Requested sessions | New in `807c4e1`. `request_session` always parks (`classify.py`, blamed to `807c4e1`). That widens A2, and its links widen A1 and A4. | run |
| Long unattended sessions | Raise the odds of A2 (overnight park) and A5 (long stale "running"). Git cannot measure a frequency. | not settleable by git |
| Mode restarts | `c4a6534`, `4f7155a`, `53e2d13` and `2d14012`, all post-dogfood. They cause nothing observed. Going forward, a restart notice can hold prompts (A3) and briefly drop a peer from the window (A1). They do not trigger A6. | run (dates), read (effect) |
| Double announce (fixed in `1363106`) | **Pre-existing at `a28f951`.** `pool._admit` called `session.announce()` and `run` called `self.announce()` unguarded. `on_announced` dates from `91d4426`. It duplicated emissions. It is not one of A1–A6's mechanisms, and git shows no link to any of them. | run |

```
$ git show a28f951:pptmstr/pool.py | sed -n '228,230p'
    def _admit(self, session: AgentSession) -> None:
        try:
            session.announce()
$ git show a28f951:pptmstr/driver.py | sed -n '2894p'
        self.announce()
$ git log --reverse -S'on_announced' -- pptmstr/driver.py → 91d4426 2026-10-20 (first)
```

## Not run

- No test and no CLI. This task executed git and nothing else.
- Which uncommitted build the dogfood ran between 11-25 and 11-29. Git has no record
  of it.
- Frequencies. "More frequent" above means more exposure in code, not a measured rate.
