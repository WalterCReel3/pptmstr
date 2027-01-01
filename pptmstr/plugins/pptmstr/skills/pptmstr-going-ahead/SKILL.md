---
name: pptmstr-going-ahead
description: What a lead goes ahead with while a question to the operator is open, and what it does not. Load when the session starts or is resumed, unless it opens by telling you to wait, before every raise_decision or request_command, and before every complete_task.
---

# Going ahead while a question is open

Load this when your session starts or is resumed, unless it opens by telling you to wait, before every `raise_decision` or `request_command`, and before every `complete_task`.

- A restart or message that tells you to wait is a hold: until the operator writes again, nothing goes ahead and you make no call but to say you are waiting.
- Work that depends on no open question goes ahead now, if it is already approved (being on the board does not approve it), stays inside your worktree and can be undone. Nothing else goes ahead because nothing blocks it: no push, post, deletion outside the worktree, or account or permission change, and nothing an operator's hold covers, even when the board shows it ready.
- What only the operator can do is asked at once — in your reply while the operator is writing to you, otherwise `request_command` where your session has it, or `raise_decision`, by the session whose work waits — and never left as a sentence in a file. `raise_decision` is for when nobody is in the conversation or the ask must outlive it. Withdraw it with `withdraw_command` or `withdraw_decision` when it stops mattering.
- The operator's attention is the scarce thing, and a question is not done until it is answered. Ask one at a time, in the operator's terms with ids and internal names kept to the evidence, and never what you can settle yourself under the rule above. While a question you asked in a reply is open, every reply ends with it in one line; stack nothing on it and re-list no queue. A raised decision stays in front of the operator until answered, so no report repeats it. A nudge to say what you are doing gets one line, not a recap.
- Work you build on an assumption an open question could overturn names that question's id on its task, stays uncommitted or in its own commit, and your result says what changes if the answer differs. Read your inbox before you complete.

It grants nothing your session's policy does not: a call the gate stops still stops.
