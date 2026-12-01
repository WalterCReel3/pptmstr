# A link owns its conversation

**Dated:** 2026-11-20 · **Status:** direction decided by the operator. R1 is built (board task
link-3): linking asks nothing of either member's board. A window that writes no channel log
(`board_log` off, or `--fake`) still links, and the operator is told, when the link is made, that
it and its conversation last this run only (link-3b): told, not refused, since no rule refusing it
was decided. Requirements below are the lead's and not agreed until the operator reads them. ·
**Found by:** `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` (a coordinator over five
leads, four days), read against this tree, and the operator's report that valid links needed an
app restart before they could be made. · **Evidence:** HEAD `a28f951`. Everything below is
**read** (code or records); nothing was run or measured. · **Supersedes:** where peer messages are
stored (Decided 6) and the recording precondition on linking (Decided 9), both in
[`2026-10-17-two-leads-in-one-window-share-a-channel.md`](2026-10-17-two-leads-in-one-window-share-a-channel.md).

## The change in one paragraph

A peer message is filed today in its **sender's** board log, with the mark that its recipient was
handed it (`boardfacts.py`, `session_id = concern.sender[0]`). One conversation is therefore split
across two logs, each half restored only when its own sender's session is resumed, and linking
requires both members' boards to be recorded so that neither half can go unsaved. The link itself
already has a log of its own (Decided 9). This record moves the conversation into that link: every
message, every read mark and every withdrawal is appended under the link, and the store derives
wakes, held mail and owed answers from it as it does now. Nothing about a link then depends on
either member's board being recorded.

## What the operator decided

- **D1 — the conversation belongs to the link.** The operator, 2026-11-20, after the lead argued
  against it: "From my vantage point C is larger but is the right shape and persistent." And on
  why: "In my view, linking and inter-session coordiation is been a huge unlock and losing that on
  flakey state is a loss and frustrating. Chasing quirks of sync/state bugs would be a failure in
  moving forward."
- **D2 — a breaking change, with no migration.** "Let's do a breaking change where no migration is
  needed. For an old session I was to be able to just relink using the new system." And: "I only
  have a handful of users and this is acceptable."
- **D3 — mail is visible whichever side resumes.** Asked whether lead B should see lead A's
  message while A's session is down: "Upon reading, this seems more natural to me." This reverses
  Decided 6's "Resuming only the recipient doesn't surface it". Decided 6's ruling that "the rx'er
  has no responsibility to the sender" stands: a question becomes the recipient's to answer when it
  is handed over, not when it is sent (Decided 4), so visible mail creates no obligation by being
  visible.

**Not measured, deliberately.** Which failure forced the operator's restarts (likely
`_stop_recording_everything`, `app.py:1891`, which ends recording for every session after one
board fact fails to derive) and which drop path the retrospective's §2.6 hit were not established.
D1 removes the dependency all of them share, so which one fired does not change what is built.

## Why linking depended on board state

Decided 9 required both members "running and recording" because a message lived in its sender's
log: a link to an unrecorded member would survive a restart while that member's messages did not.
The check runs only when a link is made (`session_menu.link_peers`, `model.link_refusal`), and
recording can be lost but never regained within a run, so a pair that was valid at startup could
become unlinkable until restart. `peer_deliverable` does not check recording, so a link whose
member stopped being recorded after it was made carried unsaved mail anyway. The refusal text
"a link is kept in no other place" (`session_menu.py:303`) has been untrue since Decided 9 gave
links their own log.

## Requirements (lead, not yet agreed)

- **R1 — no board dependency.** Linking needs both sessions to be leads that are running in this
  window, and nothing about their boards. `LINK_NOT_RECORDED` and the `recording` argument to
  `link_peers` go.
- **R2 — a failed append does not end the link for the run.** `ChannelWriter` stops a link's
  recording for the rest of the process when one fact fails to land (`channels/log.py:467`). That
  is tolerable for two rare records and is the U2 failure again once every message passes through
  it. The writer retries, and the link's state says when its log is behind; recording is never
  lost one way for the run. The writer is the link's only appender (scope: one window).

  **As built** (link-1, link-1b, link-1c): a failed append is held and tried again, and the
  operator is told when a link falls behind, again while it stays behind, and when it catches
  up. Two failures are not retried, because no try can land them: a record too large or not
  encodable, and an append that landed behind a missing ordinal (R3's gap, below). Each is
  reported once, as not written, and the link's later facts go on past it. A relink's sweep
  that holds an earlier link's close holds the new link's creation until that close lands, so
  the two are never both live at the next start (`ChannelWriter`).
- **R3 — messages beside the link's records, not among them.** A link's log is a directory of
  numbered records read whole. Every checkout and worktree shares `~/.config/pptmstr`
  (`settings.config_dir`), so builds from before this change read the same links. Such a build's
  relink sweep closes an earlier link whose log holds a record kind it does not know (`owes_close`).
  Messages therefore go in a subdirectory, e.g. `channels/<name>/<link-id>/messages/`. The reader
  takes only names spelled exactly like a record (`journal/files.py:92`, `_ordinals`) and the
  link listing looks only at the level above, so a subdirectory is invisible to every existing
  build.

  **A missing numbered file in `messages/` ends the conversation at it, and the reader does not
  read past it.** The journal never does (`journal/files.py` `read`: the first ordinal absent
  ends the log), and a conversation has the same reason as a board: its records are about each
  other. A delivery mark, an edit or a withdrawal is a record about an earlier message, so a
  reader that skipped the gap could hand over a message whose withdrawal was the record lost,
  quoting to its recipient what the sender's gate took back (R6). What happens instead: no
  append fills a missing ordinal, so every later message of that link is written behind the
  break and reported not written, each one to the operator (`_not_written`), and is not tried
  again, since a retry would write it twice. At the next start the link restores as it did, its
  conversation is read up to the gap, and the short read is logged. The remedy is the
  operator's: relinking the name makes a new link with a conversation of its own, and the sweep
  closes this one. Only a record file deleted by hand, or lost by the disk, makes a gap; this
  build's appends never do.
- **R4 — a link made by this build says so.** The subdirectory, or a first record in it, is
  created with the link, so an empty conversation is told apart from a link made before this
  change.
- **R5 — mail before its sessions.** Conversations are read at startup, before any session is
  resumed, and held outside the store (`app.LinkMail`). A session's link mail is handed to the
  store once, at its launch, behind its announce and ahead of its settle; the store places a
  message when either of its parties has a card (link-2, `ChannelsRestored`). So the store does
  hold the id of a party with no card, the other end of a message beside a card; the ids are
  minted message ids and a node id the link names, which is the narrow case of
  `_open_board_log`'s reason for restoring nothing it cannot show, and was accepted. A session
  that never comes back under its id leaves its link's mail on disk (scope: no successors).

  Two limits of that reading:
  - **Mail between two cards neither of which is launched never reaches the store**, so it is
    not in the link's thread and fleet search does not see it, until one of them is launched.
  - **The hand-over is once.** If the session is never announced, or the store refuses a
    message (its fields do not hold for the link), that mail is not in the store for the rest of
    the run, and the other party's later launch does not bring it. It is still on disk, and the
    next start reads it again.
- **R6 — authorship stays with the sender.** Storage moves; authority does not. Only the sender
  withdraws (P3, `peer-retracted`), the operator's edit in flight happens at the sender's gate, and
  `basis` is the sender's claim. So a message is not its recipient's until it is handed over, and
  no read gets round that: what the operator withdrew or edited at the sender's gate is never
  quoted to the recipient in its earlier form (R7's rule for history; link-4c, from reviewer-5's
  review of the link build).
- **R7 — reading is the acknowledgement, and history can be re-read.** `read_peer_messages` keeps
  marking what it hands over as delivered. A question stays owed until a message answering it
  arrives. A lead gets a read of a link's history, which closes the retrospective's loss of
  delivered messages to compaction (§2.1, §5).

  **History quotes only what is the reader's** (`channels.text.peer_history_text`). In full:
  every message the reader sent, and every message it was handed, in the version it was handed;
  an edit in flight is the only body there is. A message to the reader not yet handed over,
  including mail a closed link holds back, is a count ("N not yet handed to you") with no subject
  or text. A message withdrawn before it was handed over is not said to exist to its recipient. One
  withdrawn after it was handed over is listed and marked withdrawn, since the reader was handed it
  once. A correction not yet handed over is not named on the message it supersedes.
- **R9 — a conversation is not readable or writable by path.** Found during the build (builder-23, read): the
  gate's records roots are `sessions` and `boards` (`gate/reach.py`, `_RECORD_ROOTS`), so `Read`,
  `Glob` and `Grep` of `~/.config/pptmstr/channels/...` auto-approve for any session on every
  policy, and the sandbox denies only the sessions directory to Bash (`gate/sandbox.py`). Today
  peer messages sit in the sender's board log, under a protected root; moving them under the link
  would expose every conversation to every session. So `channels/` is closed to direct reads and to
  Bash for every session, and a lead reads its own links only through the peer tools, which check
  membership. A per-link membership rule in the gate is not needed while the tools are the only way
  in.

  Writes are closed the same way (gate-1c; builder-12 found them open after gate-1, read). pptmstr
  reads a link's log back as what was said on it, so a session that wrote there could forge or
  rewrite a conversation. `Write`, `Edit`, `MultiEdit` and `NotebookEdit` whose target is under
  `channels/`, by any spelling, are refused on every policy (`gate.reach.channels_written`, `DENY`
  in `gate.classify`, ahead of the records rule). They are refused, not parked, as reads are: the
  operator is not the gate on a conversation. The sandbox's `filesystem.denyWrite` names `channels/`
  beside the sessions, boards and briefs roots (`gate.sandbox.denied_record_writes`), because its
  read denial says nothing about writes. A lead writes to a link only through `send_to_peer`. Every
  refusal names `send_to_peer`, `read_peer_messages`, `read_peer_history` and `read_links`. Only
  pptmstr's own writer, which is not a session, writes under `channels/`.

  **Known gap, not closed (builder-12, read).** Under `STRICT` or `PERMISSIVE` a `Bash` command runs
  outside the sandbox. If `shellscan` does not vouch for it, for example
  `python -c "open('~/.config/pptmstr/channels/...')"`, the gate cannot place its paths. The command
  parks, and the operator can approve it, as a read or a write. The session records have the same
  gap. Closing it needs either containment on every policy or a gate that can read an interpreter's
  arguments. Neither is in this build.

  **Known gap, not closed (reviewer-5, read).** A session running a pptmstr build from before
  gate-1 has no `channels/` closed root and no sandbox deny, so it can read or write conversations
  by path. This build cannot close that: the gate that would refuse it is the older build's.
- **R8 — old links and old mail are left alone (D2).** This build does not restore peer mail from
  board logs and does not deliver over a link made before it; it reads past `peer-posted`,
  `concerns-delivered` for peer messages and `peer-retracted` in board logs without failing the
  restore. A link made before this change shows as one to relink. Relinking its name makes a new
  link and the sweep closes the old one, as it does now. Nothing is copied and nothing is deleted.

## Scope the operator set, 2026-11-20

- **A link belongs to two session instances.** Asked about handing links to a successor: "let's
  leave out successors. Links are specific to instances of sessions for now". An instance is a
  session id. A link's members are fixed ids (`Channel.joins`, `channels/records.py:211`), and a
  resume keeps its id (2026-08-31 D2), so a resumed session keeps its links. A fresh session or a
  fork has a new id and is linked again. On forks: "Forks are unique and shouldn't inherit at this
  point." The retrospective's two coordinators on the same leads
  (§2.6, §3 row 12) are not addressed here.
- **Decisions stay where they are.** Asked whether decisions raised on a link move under it: "Not
  now". They remain in the asker's log (Decided 13).
- **History size is not a concern.** "Message history shouldn't be large. I'm not worried about the
  data set." Link logs stay read whole at startup.
- **One window.** "The two windows questions should be postured as though it doesn't happen. (we
  may want session locks to windows to prevent weirdness)." The writer assumes it is the only
  appender to a link. A lock binding a session to one window is a possible later guard, not part
  of this work.

## Open

- **O1 — team mail.** Concerns inside a team stay in board logs. One record type then has two homes;
  whether `Concern` splits is the 2026-11-07 channels record's question.

## Not doing

- **Successors, decisions under the link, a history size limit, more than one window** (scope
  above).
- **A migration** (D2).
- **Linking unrecorded sessions with a warning, as a stopgap.** It would be removed as soon as R1
  lands. Asked of the operator: if the restarts are too costly to wait out, it is one change.
- **Recovering board recording for linking's sake.** Recovery still matters for the task board; it
  is that record's work, not this one's.
