# Every message pptmstr writes to a session is shown as one folded line

**Dated:** 2026-12-14 · **Status:** built; this records a decision, not work to do ·
**Supersedes:** the part of the notice fold that left wakes unfolded.

## What is decided

A tools-changed notice was folded because its text is pptmstr's alone. A push and a wake
were not, because they quote what agents and the operator wrote, so a line built from their
text would have put those words under pptmstr's own mark. The operator then found the
transcript still filled with long purple messages. The way out is not to fold the text but
to build the line from something that holds none of their words.

1. **Fold by kind, never by text.** A message is folded because the place that writes it hands
   it over as a `wakefold.FoldedText`: a `str` that is the message and carries its summary. The
   transcript writes it as a `NOTICE` segment with `FOLD` meta, and the pane draws the
   summary, `[+] pptmstr: <summary>`, opened on a press. A plain `str` is written unfolded,
   and the operator's prompt is `SegmentKind.SYSTEM`, never folded however it begins. Nothing
   tests a message's opening words to decide.
2. **The summary is built from structured fields alone**: a channel's name (which is plain
   by `is_channel_name`), counts, how many need an answer, and the kind of each item (stopped,
   running again, waiting, check-in due, closed, withdrawn, decision answered or dismissed,
   command ended, concern to read). Never a card's title or project, a message's subject or
   body, a reason, an error, or the text of a decision or command. It is computed at the
   write site from the objects the message was written from (`wakefold.push_summary` from
   the wakes, the link views and what the push carried), not by parsing the rendered text,
   so a change to the push's wording cannot move what the summary says. It is cut to
   `wakefold.SUMMARY_CHARS` with an ellipsis.
3. **The model is sent every byte.** `AgentSession._wake_now` hands the client the text as a
   plain `str`; only the transcript's display changes. RAW and the clipboard keep the whole
   text. An opened fold is set by the library, one row for each line (`_Blocks._rows`, the rows
   of a tool block), so it selects and copies as an unfolded message does: by drag, by Ctrl+C
   (also once its generation is out of sight, `_copy_undrawn`) and from the log's menu, at
   every size of "Tool output". Two things differ: a selection ends with the fold's own rows
   and does not run on into the runs around it, and a find hit tints the whole fold (see the
   limits). A shut fold is one ImGui line, which has no selection to drag across.

## Why a `str` subclass

The message travels through `app._wake`, `SessionPool.wake`, `AgentSession.wake`, the outbox,
and the held-and-resent texts that an error withholds. A `str` that carries its summary goes
through each unchanged, compares equal to its text (so a resend deduplicates as before), and
becomes a plain `str` under any string operation, so a summary is never carried onto text it
was not built for. The cost is that a site which forgets to hand over a `FoldedText` writes an
unfolded message, visibly and never wrongly.

## Every write site of a message to a session

| Site | Message | Folded |
|---|---|---|
| `app._push_writer`, through `app._wake` | the push: mail, withdrawals, stops, lifts, closes, check-ins, waits, decision and command lines | yes: `wakefold.push_summary` |
| `app._ask_answer` | the operator's ask that a lead answer a question | yes: `wakefold.question_summary` |
| `app._tell_charter` | a charter edit | yes: `wakefold.charter_summary` |
| `AgentSession._retry_after_limit` | the limit retry, which does not open with `PPTMSTR_SAYS` | yes: `wakefold.RETRY_SUMMARY` |
| restart notice, in `AgentSession.run` | the restart's hand-over | yes: `driver.notice_summary` |
| `AgentSession.notify` | the gate or sandbox moved, tools changed | yes: `driver.notice_summary` |
| `AgentSession._resend` | a withheld text offered again | as it was first written |
| `AgentSession.send`, through `app._send` | the operator's prompt | never |

## Fixed after the review

- A summary said "N decisions ended" for the decisions a push carries, which are raised and
  still open; it says "raised". Every other kind word was checked against the field it reads.
- A push carrying only questions the lead still owes is summarised as owed questions on the
  link (`Snapshot.peer_owing`); a message wake whose link the store does not hold is "a message
  from a linked lead", where it was guessed to have closed.
- A test pins each write site through its real call path and reads the segment's `FOLD` meta,
  which a plain `str` would fail: the push, the ask, the charter tell, the limit retry, a kept
  text resent after an error, the restart notice and `notify`.
- The height guess counts a shut fold as its summary line and an open one as its whole text
  (`Generation.folds`, `_guess`).
- The folds of a run are found by bisection (`NodeTranscript.fold_starts`), so a frame with
  find open does not pass over every fold of the session for every hosted run.
- An opened fold is the library's rows at every size of "Tool output", where a tool block's
  rows are the library's only at the default one: the gate that lines a block's ImGui rows up
  with the library's does not apply to rows that have no ImGui rows beside them.
- A feed that begins inside a fold holds only the lines of it from there, so the height guess
  takes away only what the run holds of a fold (`NodeTranscript.fold_rows`), and is never
  below nothing. A negative guess puts a generation's top above the one before it, and the
  window does not draw it.
- Ctrl+C copies an opened fold's selection when its generation is out of sight.
- A push's summary counts the messages its text counts: one a later message supersedes is
  left out of both the count and the number needing an answer.
- A fold's find matches are kept by the needle, as a block's are, and its rows are dropped
  when it is shut.
- `Folded` became `FoldedText`, since `ui.fleet_view` has a `Folded` of its own.

## Known limits

- While a find hit is inside an opened fold the whole fold is tinted, where an unfolded
  message marked only the matching text: the tint is drawn by the pane over the group, and
  the library's marks are not handed to the fold's rows.
- The library sets a size of "Tool output" it has not drawn at from the frame after the change;
  an opened fold is drawn as ImGui lines for that one frame.
- A push that carries only a pause's or a contract's clauses is summarised as "a message".
- The restart and `notify` summaries still come from `driver.notice_summary`, which cuts the
  notice's text: those texts are pptmstr's alone, but it is the one summary not built from
  structured fields.
- The line budgets (`_GENERATION_LINES`, `_TYPESET_KEEP`, WRAP's window) still count a fold's
  text, so one long push can fill a window of WRAP.
