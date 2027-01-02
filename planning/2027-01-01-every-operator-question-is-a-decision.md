# Every operator question is a decision, and a reply holds none

**Dated:** 2027-01-01 · **Status:** built (agent text only; no pane or record changes) ·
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
was the asker's discipline in repeating it. A raised decision is a record that stays listed in
OPEN WITH YOU until it is answered, dismissed or withdrawn, so keeping it in view is the tool's job
and not the lead's. Two limits on that: SESSION's line counts it only where a session is under the
cursor (the TRIAGE layout has no SESSION pane), and a decision raised with a `channel` is gated as a
peer call is. On an attended STRICT or PERMISSIVE session it is held as an approval: NEEDS YOU
draws it as the decision it would be (`HeldDecision`), SESSION's line counts it as an approval, and
OPEN WITH YOU lists no approvals, so it is not in that pane until the operator approves it. A
headless STRICT or PERMISSIVE session has the raise refused instead, and an `AUTONOMOUS` session
auto-approves it.

## What is left in place

The OPEN WITH YOU pane (`pptmstr/ui/open_pane.py`) and its tests are unchanged. Its module
docstring lists four sources: open decisions, asked commands, the `Open with you:` line of a
lead's latest finished reply (`open_ask`), and a linked lead's wait.

- The pane lists every decision that is open, and every question a lead puts to the operator is now
  a decision, so it lists every ask except a channel raise still held at the gate. Asked commands
  and a linked lead's wait are other sources and are unchanged.
- Its reply-line source goes idle for a lead following this prompt, which no longer writes an
  `Open with you:` line. A session that does not follow it still feeds that source.
- The parser and its tests stay. Removing that source is a possible follow-up, and it is the
  operator's to decide.
