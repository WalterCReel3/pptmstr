# Every operator question is a decision, and a reply holds none

**Dated:** 2027-01-01 · **Status:** built (agent text only; no pane or record changes; the OPEN WITH YOU pane was removed
2027-01-02, see the end) ·
**Decision:** dq-4c16d0cb7601 · **Supersedes:** the asking-in-the-reply part of
[`2026-12-03-the-operator-keeps-one-question-in-view.md`](2026-12-03-the-operator-keeps-one-question-in-view.md)
(the "Built by `guidance`" section's guidance: ask in the reply while the operator is in the conversation, raise only when
nobody is, and end every reply with an `Open with you:` line). The rest of that note stands.

## What a lead is now told

- Every question to the operator goes through `raise_decision`, whether or not the operator is
  in the conversation, with the context to answer it without having seen the work.
- A step the sandbox denies is still a command asked with `request_command`, not a decision.
  Several texts that only a contained session carries name it (the command section and its
  helpers, `_granted_lines`, `driver._sandbox_now`, the tool's own description). Among the texts an
  uncontained lead reads, only the `pptmstr-going-ahead` skill names it, which every lead loads and
  which hedges with "where your session has it"; `_asking_lines` is shared with uncontained leads
  and names none.
- One at a time, in the operator's terms, ids and internal names kept to the evidence, and never
  what the lead can settle itself within the going-ahead rule.
- A raised decision is already in front of the operator, so a report does not repeat it; a
  decision already open is named by its id and not raised again (the duplicate refusal in
  `bus.py` is unchanged).
- A message asking what the lead is doing gets one line, not a recap.
- The sentence that the asking rule narrows nothing the gate holds is unchanged.
- An autonomous session (the `AUTONOMOUS` policy; a headless STRICT or PERMISSIVE session is not
  told this) is told the same: when the operator writes to it, scope and priority are theirs and
  a question it has for them goes through `raise_decision` even while they are writing to it. The exception for a conversation
  is gone from that rule, from the `raise_decision` description and from the tool guidance.

Where this lives: `_asking_lines`, `_unattended_rule_lines` and the `raise_decision` bullet in
`pptmstr/templates.py`; `RAISE_DECISION` in `pptmstr/bus.py`; the `request_command` and attention
bullets, and bullets 2 and 5 (which name an open question or command request), of
`pptmstr-going-ahead/SKILL.md`; pinned in `tests/test_guidance_text.py`,
`tests/test_going_ahead_skill.py` and `tests/test_templates.py`.

## Why

A reply is transcript, and the transcript scrolls: a question asked there is gone from view as
soon as the next tool card or reply lands, and the only thing keeping it in front of the operator
was the asker's discipline in repeating it. A raised decision is a record that stays an open
obligation until it is answered, dismissed or withdrawn, so keeping it in view is the tool's job
and not the lead's. Where it is in view depends on the layout: TRIAGE lists it as a NEEDS YOU row;
FOCUS does not dock NEEDS YOU and shows it as a rail badge, in the banner under SESSION
and in the status-bar count (see the section below). Two limits on that: the banner counts
it only where a session is under the cursor (the TRIAGE layout has no SESSION pane, so there it is
the NEEDS YOU row and the status-bar count), and a decision raised with a `channel` is gated as a
peer call is. On an attended STRICT or PERMISSIVE session it is held as an approval: NEEDS YOU
draws it as the decision it would be (`HeldDecision`) and SESSION's line counts it as an approval.
A headless STRICT or PERMISSIVE session has the raise refused instead, and an `AUTONOMOUS` session
auto-approves it.

## The OPEN WITH YOU pane is removed (2027-01-02)

Every question a lead puts to the operator is a decision and every decision is a NEEDS YOU row, so
the pane listed nothing NEEDS YOU does not. It is removed with `pptmstr/ui/open_pane.py` and its
tests, and with it the `Open with you:` reply-line source (`open_ask`) and its parser. Its asked
commands are NEEDS YOU rows too. A linked lead's wait rows are dropped; the wait-wake stays (see
[`2026-12-11-a-delivery-sweep.md`](2026-12-11-a-delivery-sweep.md)). The history of the session
under the cursor (closed decisions, ended commands) is drawn in DETAIL (`pptmstr/ui/history.py`).

### FOCUS keeps no list of open items (dq-38d16b1fb6ac)

Decided 2027-01-02. The pane was the only per-item list of open decisions and asked commands that
the FOCUS layout could show, because NEEDS YOU is not docked in FOCUS (`_focus_layout` in
`pptmstr/app.py`), and none replaces it: NEEDS YOU is not added to FOCUS. What FOCUS keeps is the
rail badges (one per kind on a card; a click points the cursor at the oldest of that kind,
`ui/rail.py`), the banner under SESSION (counts and the age of the oldest; a click opens the
oldest, `ui/attention_banner.py`), the status-bar count (`_status_bar` in `pptmstr/app.py`, drawn
in both layouts), `j`/`k` stepping through the queue (`ui/review.py`), and DETAIL for the item
under the cursor. In TRIAGE, NEEDS YOU lists every open decision and command.
