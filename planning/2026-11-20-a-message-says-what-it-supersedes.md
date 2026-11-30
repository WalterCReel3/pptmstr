# A peer message says what it supersedes, how settled it is, and as of when

**Dated:** 2026-11-20 · **Status:** design, not built, not boarded. Every requirement below is
proposed (R) and **not decided by the operator**; no operator words were given on this item
beyond the round's scope, quoted below. Board task `des-msg`, for inventory item B3 in
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md).
· **Found by:** `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` §2.1, §3 rows 1, 2
and 4, §4.4, §6, §7.1 (a coordinator over five leads, four days; its tags [obs], [lead], [inf]
are kept where cited). · **Builds on:**
[`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md) (the
"link record"): every field here rides on the message record its build (`link-1`) adds under a
link's `messages/` directory. · **Evidence:** HEAD `a28f951`, working tree as of this task while
`link-1` was being built beside it. Every `file:line` below is **read** by this task; nothing was
run. Claims taken from the retrospective are **relayed**.

The operator's scope for the round: "The scope of the work was _everything_ in the referenced
documents." and "We should not be narrowing scope."

## The proposal in one paragraph

Four optional arguments on `send_to_peer`, each the sender's statement and stored verbatim on the
link's message record beside `basis` (which `link-4` builds): `supersedes` (the id of one of the
sender's own earlier messages on the same link), `status` (`provisional` or `confirmed`),
`as_of` (a reference pptmstr resolves to a time — never a time the agent types), and `source`
(one line naming where a relayed fact lives). Nothing is stored about a message being superseded:
it is derived from the later message, as "answered" is derived today. A superseded question is no
longer owed; an unread superseded message is handed over as one line pointing at its
replacement; history keeps both whole. The recipient is shown each field as the sender's claim,
and the age of an `as_of` computed at read time, which is the one part pptmstr itself vouches for.

## What the tree has today (read)

- **No field for any of the four.** `send_to_peer` reads `channel`, `subject`, `body`,
  `needs_answer`, `re`, `quiet` (`bus.py:737-800`, `_PeerMessage`/`_stated_peer_message`) and
  emits `PeerSent` with exactly those (`intents.py:365-376`). `Concern` has no slot for them
  (`model.py:1757-1837`). The retrospective's convention was "SUPERSEDES c-…" in the subject
  (§2.1, [obs][lead]); nothing reads a subject.
- **Withdrawal is the nearest thing, and it stops where supersession is needed.**
  `withdraw_peer_message` is refused once the message is answered, and the refusal tells the
  sender to "Send a message on the same channel if what you asked has changed"
  (`channels/text.py:98-102`, `PeerWithdrawRefusal.ANSWERED`). A message read and built on is
  exactly what a correction is for; withdrawal of a read message also tells the reader only
  "WITHDRAWN BY ITS SENDER" with no pointer to what replaces it (`channels/text.py:118-144`).
- **"Answered" is derived, never stored.** `_answered` (`model.py:3933`) collects each question
  some non-withdrawn message's `re` names; `awaiting_answer` (`model.py:3945`),
  `questions_unread` (`model.py:3979`) and `owed_answers` (`model.py:3840`) all read it, and so
  do the wake (`store/waking.py:206,231`) and the read's owed list (`store/__init__.py:915`).
  Supersession can follow the same shape, per STYLE.md "Derive; do not store".
- **Cross-link references are refused for `re`.** `peer_send_refusal` refuses an `re` naming a
  message this store does not hold (`UNHELD_RE`) or one sent over another link (`OTHER_LINK`)
  (`model.py:4314-4334`, `channels/records.py:308-336`), because a name can be reused by a later
  link and Decided 12 of 2026-10-17 forbids carrying one link's content into another.
- **The header already names the sender's project.** `_peer_message_lines`
  (`channels/text.py:263-291`) names the sender with `peer_said` → `effects.peer_text`
  (`effects.py:161`), which renders session, card title and **project**. So "which repo is this
  lead in" is already shown; what is not shown is where a *relayed* fact came from.
- **Agent-typed times are known to be wrong here.** 2026-10-17 failure 1: "The pptmstr lead's
  file names ran up to 2 h ahead of the real clock (`T1700` written at 15:04)"
  (`2026-10-17-two-leads-in-one-window-share-a-channel.md`, "What went wrong", item 1).
- **Times on disk are wall-clock; in the store, monotonic, translated by the reducer**
  (`intents.py:836-841`). A command's end carries `End.at` (`command.py:679`, field `at`), and a
  command is held in its asker's session's store.
- **The link record's decoder reads only the fields it defines and ignores extra keys; a missing
  key is `Malformed`** (`channels/facts.py:193-222`, `_as` at `:225-243`, which today knows only
  a time, text and a list of text). This bears on how these fields are added (R9).

## Requirements (proposed, not agreed)

### Who sets them

- **R1 — all four are the sender's statements, set only by the sender, in `send_to_peer`.** As
  with `basis` (`model.py:1787-1791`) an operator's edit in flight changes `body` and sets
  `edited`, and the fields stay the sender's; the header's existing edited note is read with
  them. Nothing in pptmstr sets `status` or `source`, and pptmstr only *resolves* `as_of`, it
  does not choose it. Rendering (R11) never words a field as pptmstr's or the operator's: it is
  "confirmed by its sender", never a bare "confirmed".

### `supersedes`

- **R2 — a message may name one earlier message it replaces.** Refused, each with its own
  sentence, when the id: is not in the concern-id shape; is not held by this store; was not sent
  by the sender's session (one sentence for "not held" and "not yours", as
  `PeerWithdrawRefusal.NOT_YOURS` does, so probing ids tells a lead nothing); was sent over
  another link (Decided 12; same rule as `re`'s `OTHER_LINK`); is withdrawn (send a plain
  message); or is already superseded — the refusal names the message that superseded it, so the
  sender supersedes the current one and the chain stays a line. `supersedes` and `quiet` cannot
  both be set, for the reason `needs_answer` and `quiet` cannot (`bus.py:779-783`): a correction
  is something the other lead must be told of, and §2.1 is the evidence that quiet state changes
  went unread.
- **R3 — superseded is derived.** A message is superseded when a later message on its link names
  it in `supersedes` and that later message is not withdrawn, **or was withdrawn after its
  recipient read it**. A superseding message withdrawn before it was read never arrived, so the
  old message stands as if no correction was sent; one withdrawn after it was read still
  supersedes (the reader saw it), and withdrawing it does not revive the old message — the
  withdraw reply says so.
- **R4 — what supersession does to obligations.**
  - A superseded question is not owed: `awaiting_answer`, `questions_unread`, the Decided 11
    "unanswered too long" row and the wake's owed list all exclude it, through one derived set
    beside `_answered`.
  - If the new message sets `needs_answer`, it is owed in its own right, from its own delivery.
  - Supersession is allowed after the old message was answered (unlike withdrawal). The answer
    stays an answer to the old message; the new one owes an answer only if it asks for one.
  - An answer (`re`) naming a superseded message is not refused — refusing would throw away a
    written answer in the common race. The reply tells the answerer the message was superseded
    and by which id, and whether that one is owed an answer.
- **R5 — an unread superseded message is handed over as one line.** In the read that hands over
  its replacement: its header, "SUPERSEDED BY c-…, below", no body. It is marked delivered so it
  is neither counted unread nor held forever. Reason: the body of a corrected statement read
  first is the stale build the retrospective counted (§3 row 4); the history read (link record
  R7, `link-4`) keeps it whole for a reader who wants it. It is not counted in the wake line's
  unread count.
- **R6 — a read superseded message is pointed at, not repeated.** The superseding message's own
  header says "supersedes c-…" and, when the reader was handed the old one, when. No separate
  "since superseded" list is needed, because a superseding message is never quiet (R2) and so is
  always handed over and woken for. The history read marks each superseded message "superseded by
  c-…" and keeps its body; the operator's thread in DETAIL shows the same mark.

### `status`

- **R7 — `provisional` or `confirmed`, optional; absent is shown "status unstated".**
  - `provisional`: may change; do not build on it as final.
  - `confirmed`: settled where it lives (committed, merged, applied, decided), and the sender
    undertakes to supersede this message if it changes.
  - Like `basis`, it covers the whole message, and the weakest applies: one provisional shape in
    a message makes the message provisional. Refused when it is neither word (normalised for
    case, no `enum` in the schema, for `_BASIS_PROPERTY`'s reason, `bus.py:300-319`).
  - Orthogonal to `basis`: "confirmed, relayed" is a sender passing on that something is
    confirmed; both are shown and neither is coerced from the other.
  - Confirming a provisional message is sending a new one with `status: confirmed` and
    `supersedes` naming it, so a fact's provisional → confirmed history is a chain of
    supersessions, readable in the link's history.
  - **Facts, not interface shapes.** `status` is for a stated fact: merge or deploy state, a
    decision, a number. An interface shape between a provider and a consumer is
    [`2026-11-20-a-provider-publishes-its-contract.md`](2026-11-20-a-provider-publishes-its-contract.md)'s
    (`des-contract`, inventory F7): a published version, whose own status is set by its publisher,
    that a message names as `name@vN` rather than restating. Reason, agreed between the two
    records' authors and proposed, not decided: §4.4's working practice was a pin (source id and
    head) and a diff before push, and a status on free text can be neither pinned nor diffed.
    Until that record is built, a shape sent as a message carries this `status` as a fact about
    the text.

### `as_of`

- **R8 — `as_of` is a reference pptmstr resolves to a time, never a time an agent types.** It
  takes exactly one of:
  - `sent` — the sender says the state it reports was observed in the turn it sends from;
    pptmstr stamps the send time.
  - a command id (`cmd-…`) of a command the sender's session asked for and that ended with a
    run — pptmstr stamps its `End.at`. This ties a state claim to the observation the operator
    ran (the `gh`/CI reads of §2.2).
  - a peer message id (`c-…`) the sender's session was handed — pptmstr stamps that message's
    send time. When that message came over another link it is rendered as "as of a message the
    sender was handed on another of its links, at T", with no id and no content (Decided 12;
    a time is not the message's content). Otherwise the id is shown.

  A clock time, a date or anything else is refused, with the 2026-10-17 evidence as the reason
  in the sentence. The resolved time is stored on the record next to the reference, so it reads
  the same after a restart in which the command's or message's session is not resumed. To the
  recipient it is rendered as the clock time and its **age at the moment of the read**, e.g.
  "as of 14:02, 3 h 10 min before this read". That age is the staleness signal §3 row 1 asked
  for ("a staleness warning when relayed past N minutes"); no threshold is proposed (O2).
  Absent, nothing is said: most messages state no state.

  What it does not fix: §3 row 1's mechanism was "State held in context, not re-read at relay
  time". An `as_of` pointing at a four-hour-old message makes that visible to the reader; it
  cannot make a sender re-read. The briefing (R11) asks for it.

### `source`

- **R9 — `source` is one line of the sender's text naming where a relayed fact lives** — a repo
  and a ref (commit, PR, file), or another session's project. Named `source` rather than the
  retrospective's `source_repo` because what was cited in the run was as often a PR, a ticket or
  a decision as a repo (§4.4 "source ids and heads"); the narrower name is O3. One line, bounded
  like `subject` (`MAX_LINE_CHARS`), rendered between quotes as the sender's words. pptmstr does
  not check it: it cannot read other repos from the sandbox, and a check against the store's
  known projects would refuse every repo no session runs in. The sender's own project needs no
  `source`: the header already names it (`effects.py:161`). A message with `basis: relayed` and
  no `source` is **sent**, and the send reply tells the sender it named no source; refusing
  would teach agents to invent one. This is §3 row 2's failure (service B's tool parameter relayed
  as service A's API fact) and the service A lead's rule, "mark facts checked or assumed with
  their repo" (§6).

### Storage and rendering

- **R10 — fields on the link's message record, added as optional keys.** Each is a key on
  `link-1`'s message record (`supersedes`, `status`, `as_of` with `as_of_at`, `source`), and an
  absent key reads as "not stated". The current decoder makes a missing key `Malformed`
  (`channels/facts.py:225-243`), so either `link-1`'s message kind is decoded with absent → None
  for optional fields, or these keys land in the same build as `link-1`'s record so no build
  writes a message without them. A build with `link-1` but not this reads these keys as absent
  (its decoder ignores extra keys, `:215-220`), losing them silently; under the operator's D2
  ("a breaking change where no migration is needed") that is acceptable only if no such build
  is released, so this record recommends the second: ship with `link-1` or before it is
  released.

  *Built (msg-1, 2026-11-20), and how it departs from the text above.* `link-1`'s decoder now
  reads an absent key as its field's default, for fields that have one, so the first option
  was taken; every other missing key is still `Malformed`. The resolved time is named
  `as_of_wall`, not `as_of_at`, and it is held as **wall-clock seconds** both in the store and
  on disk, the one wall time on a `Concern`. The reason: a command's `End.at` is wall-clock, the
  reducer reads no clock to translate it, and the link log's writer translates only `at`. So
  `PeerSent` carries `wall_at`, the bus's `time.time()` read together with its monotonic `at`,
  and the reducer resolves through that pair. A send with an `as_of` and no `wall_at` is
  refused as unresolved, so no time pptmstr did not resolve is stored. This was a team decision
  taken unattended and accepted by the lead. It was not the operator's.

  *Absent and null are told apart (met-3b, 2026-11-22).* The store writes every key, so a key
  present and null is a sender that stated none, and an absent key is a record written before the
  field existed. Both still decode to the field's None, so every reader of a field's value reads
  as it did; the decoded `MessagePosted` also carries `absent`, the defaulted keys the record
  lacked. It is the reader's observation, never written and outside the fact's equality.
  `runmetrics` reads it: a run whose link messages carry `supersedes` (null or not) reports an
  honest 0, and only messages without the key (link mail before msg-1, and all board mail) give
  NoRecord. `basis` is not changed by this: it is a required key on the link's message record,
  and `peer-posted` has carried it since that kind was introduced, so it is not absent from any
  record a build wrote. A null basis is the sender giving none, which leaves whether the
  message was a relay unknown, so met-3's NoRecord for it stands.
- **R11 — rendering to the recipient.** The `read_peer_messages` header (`channels/text.py:285-290`)
  gains, after `basis` (`link-4`): "supersedes c-…", "provisional, by its sender" or "confirmed by
  its sender" or "status unstated", "as of T (age)", and `source` between quotes. The send reply
  echoes what was stored and, for `relayed` with no `source`, says so. The history read and the
  DETAIL thread show the same marks and "superseded by c-…". The tool description says what each
  field means and that `confirmed` is an undertaking to supersede.

  *Built (msg-3b, 2026-11-22), narrowing R7's "absent is shown".* All marks come from
  `channels.text.message_marks`, so the reads, the history and the thread cannot differ, and the
  basis is now the first of them, which puts it on DETAIL's thread line too. A status is shown
  whenever its sender stated one. "status unstated" is shown **only on a message whose basis is
  `relayed`**. Any other message with no status says nothing about status. The reason is that
  printed on every header, the mark was noise on a long thread, as both builders of msg-2 and
  msg-3 reported. The one message whose silence misleads is a relayed fact with neither
  provisional nor confirmed (§3 row 4), because a reader takes it as settled. A team decision by
  the lead, taken unattended; not the operator's.
- **R12 — the briefing names them.** The leads' briefing (`templates.py`, the work `prop-1` is
  doing for E1) tells a lead carrying a ruling or fact to another link to set `basis: relayed`,
  `source`, and `supersedes` when it corrects an earlier relay, and to give `as_of` for any
  stated PR, deploy or decision state. Until this is built, the briefing must not name these
  arguments.

## Not doing

- **Team mail.** These are peer-message fields; `post_concern` gains none of them, and
  `Concern.__post_init__` refuses them without a channel as it refuses `re` and `needs_answer`
  (`model.py:1839-1854`).
- **Filtering the acknowledging read by these fields.** Reading is the acknowledgement (link
  record R7); a filter on `read_peer_messages` would leave unread mail behind it. Filtering the
  history read is O1.
- **A ruling object.** The operator answered E1 (`dq-60150a946159`): "No. A ruling goes to the
  link and the sessions need to know how to propagate. Lean into the LLMs in this case." These
  fields are what a lead carrying a ruling uses; they are not one.
- **Tool-side `gh`/CI probes** (§3 row 1's alternative). They are command policy (inventory D2).

## Open

- **O1 — filtering the history read** by status, superseded, or source. Useful for a cold
  coordinator; not needed for the fields to work.
- **O2 — a staleness threshold.** The proposal shows age and sets no "stale after N minutes".
  Decided 11's "keep it simple, don't try to buffer or infer" argues for none; the retrospective
  asked for one.
- **O3 — `source` or `source_repo`.** The wider name is proposed (R9); the operator may prefer
  the name the leads asked for.
- **O4 — a decision id as an `as_of`** (`dq-…`, stamped with when it was answered). Left out
  because a decision on another link is not readable from this one; it would render like the
  other-link message case.

  *2026-11-20, ruled (`dq-3cc314c523f9`), on that other-link message case:* asked whether a
  message's "as of" may point at a message on another link (its time, not its content), and
  whether a coordinator may forward a provider's published contract to another link: "Yes. to
  both". R8's third form is admitted as proposed: a `c-` id the sender was handed on another of
  its links resolves to that message's send time and is rendered with no id and no content. The
  boarded msg-1, msg-2 and hands-h4 refused that form until this ruling; the lead amends them.
  This note is placed here because no open point names the other-link case; O4 (a decision id)
  is not ruled by it.
- **O5 — `read_pending` (`des-pend`)** could list provisional messages a lead was handed that
  nothing has superseded. That record's call.

## Build plan

All four wait on `link-1`, `link-2` and `link-4` (same records and the same files). Each writes
tests for what it changes; none edits another's files.

1. **msg-1 — record, model and refusals.** Fields on `Concern` and `PeerSent`; on `link-1`'s
   message record with absent → None (R10); the derived superseded set and its use in
   `awaiting_answer`, `questions_unread`, the Decided 11 row and `owed_answers` (R3, R4);
   `peer_send_refusal` gains R2's refusals and R8's resolution of `as_of` from the store.
   Files: `pptmstr/model.py`, `pptmstr/intents.py`, `pptmstr/channels/records.py`,
   `pptmstr/channels/facts.py`, `pptmstr/store/peers.py`, `tests/test_peer_concerns.py`,
   `tests/test_channels.py`.
   *Must not break:* "A message that states none of these fields is stored, owed and handed
   over exactly as before, and a superseded question is never listed as owed."
2. **msg-2 — tool surface and rendering.** `send_to_peer` arguments and their refusals (R2's
   shape checks, R7's words, R8's forms, R9's length; `supersedes` with `quiet`); the read
   header, the one-line unread superseded message (R5), the answerer's and withdrawer's replies
   (R3, R4); the wake count excluding superseded unread mail. Files: `pptmstr/bus.py`,
   `pptmstr/channels/text.py`, `pptmstr/waketext.py`, `pptmstr/store/__init__.py`,
   `pptmstr/store/waking.py`, `tests/test_peer_tools.py`, `tests/test_peer_wakes.py`.
   Depends on msg-1. *Must not break:* "Every field is shown as its sender's statement, never
   as pptmstr's or the operator's, and no as_of is shown that pptmstr did not resolve."
3. **msg-3 — the operator's thread.** DETAIL's link thread shows the same marks and
   "superseded by". Files: `pptmstr/ui/detail.py`, `tests/test_detail.py`. Depends on msg-1 and
   `ui-1`. *Must not break:* "Every message body in the thread stays visibly marked as
   agent-written."
4. **msg-4 — the briefing.** R12. Files: `pptmstr/templates.py`, `tests/test_templates.py`.
   Depends on msg-2 and `prop-1`. *Must not break:* "The briefing names no argument the tools do
   not take."
