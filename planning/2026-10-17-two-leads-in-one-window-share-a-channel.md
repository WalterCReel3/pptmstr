# Two leads in one window share a channel

**Dated:** 2026-10-17 · **Status:** the channel is built and the deliverables exchange is not. Built in PR #23
(`b72a48a`), checked in the tree: Session ▸ Link leads, `send_to_peer` / `read_peer_messages`,
the link log (`pptmstr/channels/`), channel decisions readable by both leads
(`Snapshot.decisions_readable_by`), and the unanswered-question row (`PeerQuestionUnanswered`,
`Settings.peer_answer_age_s`). The rest of Decided 1–13 is recorded built by
`2026-11-06-refactor-graph/planning-status.csv` and was not re-checked here. Not built: proposal item 1's other half, naming an existing session
in the launcher (B7 of `2026-11-20-the-coordinator-retrospective-against-the-tree.md`), and the
deliverables exchange (`publish` / `read_deliverable`; no such tool is in `pptmstr/`), which
`2026-11-20-a-provider-publishes-its-contract.md` takes up as a design, not built and not decided
by the operator. Decided 6 and 9 are
partly superseded by `2026-11-20-a-link-owns-its-conversation.md`; the notes are inline. When
written, the operator said: "write up this planning but do not board anything. I'm going to start
a new session for this."
· **Builds on:** [`2026-10-12-wiring-the-inter-team-record.md`](2026-10-12-wiring-the-inter-team-record.md)
(the request channel left unbuilt, decision 4 on delivery) and
[`2026-10-16-an-answer-wakes-its-asker.md`](2026-10-16-an-answer-wakes-its-asker.md) (the wake path).

## Why

On 2026-10-17 the ui-rework lead produced the screenshots, loops and crops for the holond-brand
session's product page (v1–v4). The two leads had no channel between them, so they talked through
files. Each wrote only in its own tree and polled the other's with
`scripts/watch_dir.sh`. The rules were `shots/lander/PROTOCOL.md`, improvised by the ui-rework
lead. The operator then asked to "codify that feature into pptmstr in a way that would be
seamless … more pptmstr MCP features that allow addressability between leads. The file system
coordination could still be the delivery functions but the awareness, triggers and checks happen
on the bus."

## What the file protocol did (counted from the two folders; run)

- 35 messages in about three hours: 21 from the pptmstr lead, 14 from the brand lead. Replies
  usually arrived 1–3 minutes after the other side wrote. No message was lost. Neither side wrote
  into the other's tree.
- Real decisions crossed the boundary: the "cost" copy was rewritten after a run showed it false;
  the master size changed to 1572×900; the spotlight mask was settled.

**Corrected by measurement** ([R3](#evidence-from-the-channel-topology-research-r1-r5), `r3_count.py`, file mtimes
as the clock, re-run by the gate). The counts above were taken partway through the run:
- **Messages:** there were 41 (23 pptmstr, 18 brand) over 233 min.
- **Replies:** not counting acknowledgements, a needs-answer was answered in a median of 0.84 min (p90 25.9 min), and
  one (`T1350`) was never answered.
- **Crossings:** messages crossed once, not twice.
- **Typed timestamps:** pptmstr's typed names were wrong in both directions (−127 to +122 min). Even the brand side's
  names put two of its messages in the wrong order.
- **Who else was in the conversation:** every third party was either above both leads (the operator, whom the brand
  lead called "founder") or below one lead (its builders). There was never a peer third team.

**What went wrong, worst first:**
1. **Timestamps an agent typed were wrong.** The pptmstr lead's file names ran up to 2 h ahead of
   the real clock (`T1700` written at 15:04); the brand lead's were right. Ordering by name
   interleaved the two logs wrongly, and twice messages crossed without either side seeing it.
2. **Scope grew through approvals nobody could verify.** v2, v3 and v4 each arrived as "the founder
   said yes (relayed)". The pptmstr lead accepted each one; the only check was that the operator
   was present in that session and could have objected.
3. **Waking was manual and noisy.** About 20 re-arms of a polling script. Three false wakes came
   from the brand session's own builder results before a name filter was added.
4. **No receipts.** A message was known to be read only when it was answered.
5. **The lead was a relay.** Each brand request was copied by hand into a builder concern.
6. **No view of the channel.** "Is the other side alive?" and "what is still open between us?" had
   no answer except the lead's memory.

## The operator's constraints

- "I did have both teams in the same process/window. I think that's the easiest, UX-wise, so
  inter-process is a less important consideration."
- "The charter is gated unless, of course, we're in autonomous mode."

## The proposal

A channel between two leads, held in the store of the one window. That's the same place concerns
and decisions live, so it needs no files, no watcher and no on-disk format of its own.

1. **Linking is the operator's act.** Select two session cards and choose Session ▸ Link leads, or
   name an existing session in the launcher. Linking asks for a **channel name** and a short
   **charter** (what each side may ask of the other). No agent can link itself, and none can see
   a session it isn't linked to: discovery is the link.
2. **Bus tools:**
   - `send_to_peer(channel, subject, body, needs_answer, re)`;
   - `read_peer_messages(channel)`.

   **The store stamps** ordering, wall-clock time, sender identity and read receipts, so nothing
   an agent types decides them (failure 1). **Peer text is quoted** like any agent's text (`| `),
   so it is never read as an instruction from pptmstr or the operator. **Delivery wakes the
   recipient** through the existing wake path (`AgentSession.wake`, driver.py ~l.3066;
   `app._send_wakes`, app.py ~l.1124; read), so nothing is re-armed (failure 3).
3. **The gate follows the rung, with no new approval mechanism.**
   - On a reviewed rung (STRICT, PERMISSIVE), a peer message parks as `post_concern` does.
   - Work a peer asks for enters the recipient's board through `declare_task`, which already
     parks on those rungs. The parked row now carries its **provenance**: "requested by
     <peer> on channel <name>, re: <message>", and whether the request falls **inside the
     charter**.
   - On AUTONOMOUS both flow, as `approval._AUTONOMOUS_AUTO` already lets the bus calls through
     (approval.py ~l.233; read).
4. **A relayed approval becomes a decision.** Both leads are in the operator's window, so "the
   founder said yes (relayed)" doesn't need relaying. The asking lead raises a decision on the
   channel, the operator answers it once in NEEDS YOU, and **both** leads can read the answer
   with `read_decisions` (failure 2). This changes `Snapshot.decisions_readable_by` (2026-10-12,
   Q4: "the answer goes to the asker; the session root may read it").
5. **The thread survives a restart.** Channel records go into the board log with the rest of the
   board (`boardsync`, `boardfacts`). The operator restarted pptmstr mid-session on 2026-10-17.
6. **Visibility:**
   - each linked card shows its channel and the count of unanswered needs-answer messages
     (failures 4 and 6);
   - the thread is readable in DIGEST;
   - a needs-answer left unanswered past some age (not decided) surfaces in NEEDS YOU.
7. **The lead stops being a relay.** A builder can be handed a channel message by reference, as
   it is handed a task, and read it whole. Authority still comes from the lead: only the lead
   sends, and work still enters through a declaration (failure 5).

## Separate and unchanged: a deliverables exchange

The product page links by relative path into a gitignored folder of the ui-rework worktree
(`shots/lander/`). If that worktree is cleaned up, the page breaks.

- `publish(name, paths, manifest)` hard-links or copies into
  `~/.config/pptmstr/exchange/<channel>/<name>/vN/`, with a content hash, the recipe and the claims
  each file makes.
- `read_deliverable(name, version)` gives the recipient a stable path and the version history.

Neither side writes into the other's tree. This fixes the fragility directly, and it's useful
with or without the channel.

## Deferred, with the reason

- **A cross-process channel**, wiring `pptmstr/requests.py`: the operator works in one window, so
  inter-process is "a less important consideration". Its blockers from 2026-10-12 still stand: an
  unversioned record digest, and the Q3 address scheme. If it is built later, channel names
  (operator-given) should be the addresses, not session ids, so a resumed session keeps its
  channel.
  **2026-12-02:** `pptmstr/requests.py` and its test were deleted as unwired code. Git history
  keeps them. The item stays deferred and its blockers stand.
- **A general `watch(source, filter)` on the bus:** the only case that mattered today, a peer
  message, is covered by the wake on delivery.

## Decided

1. **Mixed rungs: each side's own rung governs** (operator, 2026-10-17). Sending is gated by the
   sender's rung; work landing on a board is gated by that board's rung. So an autonomous brand
   lead can ask freely, but its requests still park on a reviewed pptmstr lead. The rejected
   alternative was letting the stricter rung govern both sides. That would make a session's gating
   depend on who it is linked to, so it could no longer be read from its own card. The rung belongs
   to the board it protects.
2. **Who judges the charter depends on the rung** (operator, 2026-10-17: "the behavior you
   outlined is the ideal"). On a reviewed rung the operator judges at the parked row, and the row
   shows the charter next to the request. On AUTONOMOUS nothing parks, so the receiving lead marks
   its own declaration inside or outside the charter. The board shows that mark as self-reported,
   as it shows `basis`. pptmstr doesn't judge it: the charter is free text.
3. **A decision raised on a channel can be read by every lead on the channel** (operator,
   2026-10-17: "if this makes N>2 team coordination easier then yes"). It does: no member has to be
   named as a reader, and no answer has to be relayed. This applies only to decisions that carry a
   channel. Ordinary decisions keep the current rule in `Snapshot.decisions_readable_by`.
4. **A needs-answer surfaces in NEEDS YOU after a fixed age**, set in the one settings place
   (default 15 min; the 2026-10-17 replies took 1–3 min). It surfaces at once if the recipient
   session is dead or ended. A turn that ends without a reply is not a trigger: a lead may
   legitimately wait on its builder first. The operator added: "we should try not to drop
   messages." So a message is in the store and the board log before any delivery is tried. A
   message for a session that isn't running is held and handed over when that session resumes,
   not thrown away. NEEDS YOU is the backstop, not the means of delivery.

   **Revised by Decided 6.** "Handed over when that session resumes" assumed the recipient's
   resume was enough. As built, it isn't: the message lives in the sender's log.
5. **The record layer is the same under every topology** (operator, 2026-10-17: "yes").
   - The link record holds a *set* of member sessions, and a pair is a set of two.
   - Decisions are written to the log.
   - A message is addressed to one reader and filed in its sender's log. A send to several readers
     is several such records sharing a send id.

   The reason, from [R4 Judgement 5 and R5 finding 13](#evidence-from-the-channel-topology-research-r1-r5):
   the log format only grows, and an older build ignores a field it doesn't know. A record created
   as a pair and widened later would be silently misread as a pair, so the set has to be in the
   first version. The topology is then a rule about what a send may address, and changing it is
   not a format change.
6. **A held message is safe on disk and is delivered when its *sender's* session resumes**
   (operator, 2026-10-17: "The rx'er has no responsibility to the sender"). This is what the tree
   already does (`r5_probe_a.py`, run).
   - **Superseded 2026-11-20** for where a message is stored and when it is visible: the link owns
     its conversation, and mail is visible whichever side resumes
     ([`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md),
     D1, D3). That the recipient has no responsibility to the sender stands.
   - A message is filed in the sender's log.
   - Resuming the sender brings it back into the store, delivered or waiting, whether or not the
     recipient is running at that moment. Once the recipient is running, the message is in its
     inbox.
   - Resuming only the recipient doesn't surface it, and nothing obliges the recipient to know
     about it.
   - A needs-answer becomes the recipient's obligation at delivery, not at sending. Decided 4's
     age therefore runs from delivery.
   - The operator learns that a peer isn't running from the card's channel line (proposal item 6).
     That is visibility for the operator, not a duty for the recipient.
   - The rejected alternatives were reading linked peers' logs on the recipient's resume, writing
     each message into both logs, and keeping messages in a channel log. Each costs a new restore
     path or a new record kind, to give the recipient a responsibility the operator ruled it
     doesn't have.
7. **Pairs only, to start** (operator, 2026-10-17: "Pairs only to start. If the record is flexible
   in the future then that's a workable start"). This settles Q5 for the first build.
   - The link record holds a member set (Decided 5), and linking refuses any set that isn't
     exactly two members.
   - N>2 is reached through a lead that is a member of several pair channels, which is a
     coordinator by convention.
   - Relaxing the two-member rule later is a policy change, not a format change.
   - The topology research ([the channel-topology evidence below](#evidence-from-the-channel-topology-research-r1-r5)) found no
     evidence that separates the options. The three-team run (R5 §3 item 2, item H, in the
     channel-topology evidence) is what should come before any relaxation.
8. **H+: a peer message is a `Concern` in the store, sent and read with its own tools, and filed in
   the log under its own record kind, `peer-posted`** (operator, 2026-10-18: "Let's go with H+").
   The reasoning and every count are in
   [the peer-message-shape evidence below](#evidence-from-the-peer-message-shape-research-m1-m3),
   M2 (d) and "M2 Revised (S5; M3)".
   - **The store.** `Concern` gains `channel`, `needs_answer` and `re`. Peer-ness is derived from
     `channel is not None` and never stored as a second flag. `inbox_of` and a new `peer_inbox_of`
     split `snap.concerns` on that predicate, and a test pins that the two halves are disjoint and
     cover every waiting concern. On a peer message, `task_id` names the **sender's** task.
   - **The tools.** `send_to_peer` is in `_REVIEW`. `read_peer_messages` is in `_BUS_AUTO`, like
     `read_inbox` (corrected 2026-10-18 from "both in `_REVIEW`"). Gating a read approves the call
     before its content exists, so it would show the operator nothing. By Decided 1 the sender's
     rung governs what is sent, so a reviewed-rung reader can receive text from an AUTONOMOUS
     sender that no operator saw. Channel names never
     appear in `post_concern`'s `to`, so roles and channels don't share a namespace.
   - **The log.** `boardfacts._filed` writes a concern with a channel as `peer-posted`. An older
     build, and every build on this machine that shares `~/.config/pptmstr` is one, reads it as
     `Unrecognised` and marks the board short; it doesn't misfile it as team mail.
   - **Acceptance criteria. Each ships in the same change as the first code that writes
     `peer-posted`, not after it:**
     1. **The kind pin.** The *encoded* kind of a concern with a channel is `peer-posted`, and is
        not in a frozen list of the kinds a pre-peer build decodes (the peer-message-shape evidence below, "H+: the pin
        for `_filed`"). It is the only check that catches a widened `concern-posted` (run, M3 C).
     2. **The end-to-end round trip.** `ConcernPosted` → outcomes → encode/decode → restore →
        `BoardRestored` → the store, asserting the channel survives. It is the only check that
        catches `store._restored_concern` dropping `channel` (run, M3 C/E). The `_concern`
        generator in `tests/test_boardfacts.py` must set `channel`, or that test can't see it.
     3. **The inbox split pin** described above.
   - **Why not P.** H+ and P2 tie on silent hazards (H+ 3–4, P2 2–3, depending on the cases
     below). With the kind pin in H+'s spec, tie-break (ii) picks H+: fewer duplicated structures,
     ~31 sites against ~45. Moving H+ → P later is a store refactor with no format change,
     because the log already files peers under their own kind.
   - **`channel` is keyword-only with no default** (operator, 2026-10-18: "Yes"). mypy then
     points at every `Concern(...)` construction, so `store._restored_concern` can't silently drop
     the channel (run, M3 A: four call-arg errors). Three call sites pass `channel=None` on
     purpose. This departs on purpose from "defaults that claim nothing" for this one field,
     because forgetting it is a silent misfiling.
   - **`send_to_peer` does not accept `incident`** (operator, 2026-10-18: "No"). An incident
     reports something going wrong inside a team, to its own lead. This also leaves
     `bus._withheld`'s "reads it with read_inbox" unreachable for peers (S5 N2).

   **The earlier text of Decided 8, as it stood under measurement, is kept below.**

   ~~8. **A message between leads is its own record kind, `PeerMessage`, built on the `Concern` pattern,
   with its own tools**~~ (operator, 2026-10-17: "The peer messaging earns its own typing even though
   it feels familiar. Letting go of regularity if it's forced. Just trying to limit Don't Repeat
   Yourself").
   - **Why it's a separate type.** The two share an envelope:
     - a sender stamped by the gate;
     - the operator's edit in flight;
     - `delivered_at` as the receipt;
     - filing in the sender's log (Decided 5, 6).

     They differ in meaning, in every behaviour that matters:
     - **authority:** a peer message crosses a boundary between equals; it is quoted, never an
       instruction, and work enters only by a declaration with provenance;
     - **charter:** a peer message is checked against the link's charter;
     - **obligation:** `needs_answer` creates one;
     - **threading:** `re` links replies;
     - **addressing:** a channel the operator made, not a role;
     - **waking:** a new rule, against `_concern_wake`'s worker-to-own-lead-only rule;
     - **`task_id`:** it would be ambiguous across boards.

     As a `Concern` with optional fields, `channel is None` would silently switch all of those, and
     no type check would catch a branch that was missed. As a variant, every consumer `match`es
     over the two message types, and `assert_never` turns a missed case into a mypy error (STYLE §1,
     "Sum types, not base classes").
   - **The record kind.** An older build reads an unknown *kind* as `Unrecognised` and marks the
     board short, but ignores an unknown *field*. So a new kind is noticed where a widened
     `Concern` would be silently misread as an ordinary concern.
   - **The tools are `send_to_peer` and `read_peer_messages`, as the proposal had them.** They say
     what `post_concern` can't carry: a message across a boundary between equals (STYLE §3, "a
     channel that duplicates a path the model already has"). They also keep channel names out of
     `post_concern`'s `to`, where a channel named `builder` would be ambiguous.
   - **On DRY.** The envelope logic (gate stamping, the edit-in-flight arm, delivery stamping,
     filing in the sender's log, the restore arm) is shared by extracting helpers that both kinds
     call where the code really is the same. `Concern` is not reshaped around a shared base.
     Where both kinds keep a deliberate parallel (two record kinds, two restore arms), a test pins
     them to each other, per STYLE §3's "deliberate duplication is fine; unpinned duplication is
     not".
   - **What carries over unchanged from the evidence.** `r5_probe_a.py` proved per-sender filing
     and restore for a cross-session record. The new kind needs its own restore arm, modelled on
     the concern one.

   **Under measurement (2026-10-18).** The case for keeping `Concern` (K: optional fields plus a
   derived peer projection) was argued as devil's advocate and shifted the lead's view to roughly
   even. The operator asked for the question to be measured, "a crossroads of messaging
   implementation": every `Concern` consumer is classified by how a peer message would differ, in
   [the peer-message-shape evidence below](#evidence-from-the-peer-message-shape-research-m1-m3), with a skeptic phase. This
   entry stands until that work reports.

   **Superseded the same day.** The earlier ruling is kept below as it was written. Its reuse
   argument still holds for the envelope, and its "still open" question about tools is settled
   above.

   ~~**A message between leads is a `Concern`**~~ (operator, 2026-10-17: "My real lean is not moving
   away from the concern mechanism that's already there"). This is not a new message record.
   - `model.Concern` already has most of what proposal item 2 asks the store to provide:
     - a sender stamped by the gate;
     - `delivered_at` as the read receipt;
     - an operator edit in flight, marked `edited`;
     - an optional `task_id`;
     - `basis`.

     It already files and restores across sessions in the sender's log (`r5_probe_a.py`, run).
     `post_concern` is already in `_REVIEW`, so Decided 1 holds with no new gate.
   - What is new:
     - optional `channel`, `needs_answer` and `re` fields, which grow the format and ride the
       existing kind;
     - routing to a lead in another session (`driver.resolve_role` resolves only within a
       session);
     - a lead-to-lead branch in `store._concern_wake`, under the loop rule still to be decided.
   - The alternatives this rules out:
     - R1's "a new record, not a Concern", since revised;
     - messages in a channel log (Decided 6's rejected option c);
     - SQLite or a shared board as the home of messages;
     - a multi-recipient record.
   - Still open: whether peers are addressed through `post_concern`/`read_inbox`, with `to` naming
     a channel, or through the proposal's separate `send_to_peer`/`read_peer_messages`.
9. **The link record lives in a channel log (H2)** (operator, 2026-10-18: "H2, a new channel log.
   If the shape of the code for that could be postured for a potential SQLite switch with an
   appropriate interface then that seems the more sound").
   - **Where it lives.** A new root, `config_dir()/channels/<name>/`. Not under `boards/`: that is
     `boardsync.migrate`'s legacy root, and it would carry a channel off as if it were a session (run,
     Q1). The log is read once at startup, in the single-threaded slot where board logs are
     migrated, before any session can start. That costs about 2–10 ms for 1–10 logs with a warm
     cache (run, Q5 E, five probe runs; cold cache not measured). Then the writer takes it over.
   - **Why not H4.** In ordinary use, a copy in each member's log makes a member's log permanently
     unappendable. An unlink logged by a member that was closed at link time is a stray (run, Q5 A).
     A link landing on a session mid-resume goes unrecorded, or is silently missing
     (run, Q5 C). Full account: [Q5 in the sqlite-inspection evidence below](#evidence-from-the-sqlite-inspection-research-q1-q5).
   - **Rules that come with it:**
     - linking requires both members running and recording, and unlinking is allowed whenever the
       link is visible (the recording half is superseded 2026-11-20:
       [`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md),
       R1);
     - unlinking closes a channel and doesn't delete it;
     - a channel name can't be renamed, because the name is its directory;
     - peer messages are never pushed when a session comes up, only read
       (run, Q5 B: a session's announce can land before its restore). **Superseded by
       Decided 14:** the settle pushes mail, and still waits for the restore.
   - **The SQLite seam.** The channel log sits behind a narrow interface shaped by what the
     SQLite research found any backend must keep. That is an **append-only, ordered sequence of
     typed facts**, keyed by channel, with three operations:
     - append a fact, refusing one that loses a race;
     - read every fact in order;
     - report the log as short or stopped, with the reason.

     It is not a CRUD or query interface. A current-state table loses the properties boardlog
     keeps: contested marking, facts not results, and "short" for an unknown kind (Q1, Q4). Behind
     the seam, a SQLite backend would be one `facts(kind, body)` table whose unknown kinds the
     reader counts (Q2, S2). The file backend ships first. One contract test runs against the
     seam, so a second backend has to pass the same assertions (STYLE §3, pinned deliberate
     duplication).
     - **The cost.** It is an interface with one implementation, and it is kept to exactly the
       operations the file backend needs anyway.
     - **What SQLite would still bring with it if adopted later** (Q2–Q4, run and fetched):
       `isolation_level=None` plus an explicit `BEGIN IMMEDIATE`, and nothing else, on the 3.11
       floor; the WAL-reset bug range for the linked library version; and no hand inspection with
       `ls`/`cat`.
   **Revised 2026-10-18 (operator: "(a) Let's go with that direction"), after RV4's review of the
   first build:**
   - **One log per link, not per name:** `config_dir()/channels/<name>/<link-id>/`. A name is
     unique only among live links.
   - **A link whose log is short or stopped restores as not live.** If the log can't be read
     whole, the link isn't trusted as open: fail-safe, as "unlink wins".
   - **Why:**
     - With one log per name, a damaged record made a later close unreadable, so the link came
       back open after a restart (RV4 finding 1, read).
     - Two windows closing the same link, or one failed append, left a name short for good under
       the "short accepts only a close" rule, and nothing deletes a log (RV4 finding 2).
   - **With one log per link,** damage affects only that one link, and re-linking a name gets a
     fresh log.
   - **The cost:** one failed write closes a live link at the next restart, and the operator
     re-links it.
10. **The wake rule fails toward delivery** (operator, 2026-10-18: "Yes", replacing the narrower
    loop rule the same day). The operator's primary concern: "messages, instructions, decisions,
    etc. that get stalled on delivery just because an agent just forgets to check, which was a
    problem with the POC session." So no message's delivery depends on an agent remembering
    anything. A forgotten step costs an extra turn, never a stalled message.
    1. **Every delivered peer message wakes its recipient by default.** A *wake* is pptmstr
       starting a turn in that lead's session with a short line, such as "N unread on #channel;
       call read_peer_messages". The text itself is fetched by the read, never pushed in the wake.
       **Superseded by Decided 14.**
    2. **Wakes are coalesced per channel.** While a recipient has an unread wake pending for a
       channel, a new message updates that wake's line and adds no second wake. A burst costs one
       turn.
    3. **`quiet=True` is the sender's opt-out**, for acknowledgements and status. A quiet message
       doesn't wake; it's picked up on the next wake or read. Forgetting to mark one quiet costs an
       extra turn, the safe direction. `quiet` and `needs_answer` can't both be set.
       **Superseded by Decided 14**, by the approval of the note it cites (`actionable` replaces
       `quiet` in its step 2).
    4. **Events from the operator always wake**: an answered decision, an approved parked send.
       They can't start an agent-to-agent loop.
    5. **Backstop:** after K wakes in a row on one channel with no board or operator activity, the
       next wake is held and the channel surfaces in NEEDS YOU. K is set in the build.
       **Superseded by Decided 14**, by the approval of the note it cites: nothing is held and no
       row is raised; a link's pushes are spaced, and back off from its 8th hop.
    6. **At resume,** a member with non-quiet unread messages is woken only after its restore has
       settled (Q5 B), with a wake line and no message text. **Superseded by Decided 14.**
    7. **Decided 11's timer** still surfaces a question that was read and never answered.

    The flows and pseudocode the operator reviewed are in the lead's message of 2026-10-18, and
    are to be carried into the build plan.

    **Refined in round three** (lead, 2026-10-20, from RV-W1 findings 4 and 5, within this
    entry's intent):
    - ~~**The backstop's count resets only on progress that came from that link:** the operator
      acting on that link, or a task whose provenance is that link reaching completed.~~
      **Narrowed again (lead, 2026-10-20, RV-W12 finding 2): only the operator's own acts on
      the link reset it** (its parked sends and channel decisions, answering or dismissing a
      decision raised on it, the release button). A completed task with that link's
      provenance doesn't count, because agents alone can declare, claim and complete a
      throwaway task each turn. Unrelated board activity would also mask a loop for as long as
      either team stays busy. The cost is that a productive exchange surfaces every K wakes
      until the operator acts. K (6) is to be tuned from use.
    - **Wakes the system orders itself** (at resume, on restore) don't count toward the
      backstop.
    - **A recipient's pending wake clears when the wake is sent, not only when it reads.** So a
      lead that's woken and ends its turn without reading is woken again by the next message.
      A forgotten step costs an extra turn, never a stalled message.

    **Superseded the same day.** The earlier rule was: wake only on a message that opens an
    obligation (`needs_answer`) or closes one, and let everything else wait for the recipient's
    next look. It stalled in exactly the operator's case: a sender forgetting the flag, or an idle
    recipient making no tool call to see a notice on. The case for that rule was turns spent on
    acknowledgements (R3: 7 of the pptmstr lead's 23 messages were acks), not an observed loop.
    Coalescing and `quiet` cover that cost.
11. **The "unanswered too long" row** (operator, 2026-10-18: "keep it simple, don't try to buffer or
    infer how 'busy' the reader is. If we start seeing surfacing then that itself is a signal for
    coordination concerns").
    - A fixed age from delivery (Decided 4, 6), with no adjustment for a recipient that is mid-turn.
    - Surfacing goes to the **operator only**. The sender is not told: a notice to the sender would
      be one more wake, and one more way to loop.
    - The mechanism is the team's choice; the simplest that works is a one-shot timer per delivered
      needs-answer, re-armed on restore.
    - How often it surfaces is itself the signal: frequent surfacing points to a coordination
      problem between the two teams, not to a timer that needs tuning.
12. **A channel decision is readable by the channel's members, and the operator's answer wakes
    every member** (operator, 2026-10-18: scope from "I was framing it for forward thinking (N>2
    potential) that's also pairing compatible today … wouldn't that satisfy the need to avoid
    relay or broadcast semantics?"; waking every member, "Yes"):
   - **A decision raised on a channel can be read by that channel's members.** Membership works
     like a subscription that only the operator grants: a lead can't subscribe itself, because
     discovery is the link (proposal item 1). Today a channel has two members (Decided 7), so this
     is the pair. If N>2 is allowed later, the same rule covers N members with no change, because
     the link record already holds a set (Decided 5).
   - **No relay inside a channel:** every member reads the decision directly. **No leak across
     channels:** a lead on two channels doesn't carry a decision from one into the other.
   - **The cost, if N>2 comes:** a channel with N members is a broadcast inside that topic, and
     every message reaches N−1 leads. That is the topology research's O1, and its known problems
     are double action, "answered by whom", and bystanders being woken. Its remedies are sends
     addressed to one member and "answered" tracked per reader. The three-team run comes before
     the relaxation (Decided 7).

   - **The answer wakes every member,** not only the asker. It is an operator event, so it can't
     loop (Decided 10, item 4), and the member who didn't ask is exactly the one a relayed "the
     founder said yes" used to reach late (failure 2).
13. **Decisions are filed in the asker's log** (operator, 2026-10-18: "Yes"; Q1's H6, checked by S2).
    - Each decision has an author session (`Decision.asker`), the same shape as a message under
      Decided 5. So it needs no new root, and only the link record lives in a channel log
      (Decided 9).
    - This makes decisions survive a restart, which `model.Decision` says they don't today. Every
      option needed that, and `boardlog.py` already reserves the kind.
    - **Consequence, as with messages under Decided 6:** while the asker's session isn't resumed,
      its decisions aren't in the store, so the other member can't read them.
14. **Peer mail is pushed into the recipient's next turn** (operator, 2026-12-12, quoted in
    [`2026-12-11-a-delivery-sweep.md`](2026-12-11-a-delivery-sweep.md), which holds the design).
    Supersedes 10.1, 10.6 and Decided 9's rule that peer messages are never pushed when a session
    comes up, and records 10.3 and 10.5 as superseded by that note's approval. The text arrives
    quoted under pptmstr's heading, as the CLI delivers a background agent's result. It counts as
    delivered when pptmstr hands it to the CLI between turns, or when the turn it arrived in ends
    and it runs next on its own and that turn opens; pptmstr sees the hand-over, not a reading. A
    push handed while, or after, a turn ends in an error result counts as not taken, a rate limit
    too unless a retry is armed; whether the CLI
    runs a queued prompt after an error result is unmeasured (a live probe is the operator's to
    arrange). A recipient's pending wake clears when the push's fate is known, and a push not taken
    is pushed again.

## Questions the research raised, and where each was settled

None is open. This section keeps the history.
- Addressability: Decided 7.
- A held message whose sender isn't resumed: Decided 6.
- Where the link record lives: Decided 9.
- A decision on a lead with several channels: Decided 12.
- The idle-time trigger for the age rule: Decided 11.
- How a lead learns of a message that doesn't wake it: dissolved by Decided 10. Only quiet
  messages don't wake, and they arrive with the next wake or read.

5. **Addressability.** The operator, 2026-10-17: "we should address addressability now". So the
   pairs-only recommendation is out. What it covers instead is not settled yet.

   The lead then proposed pairs only, with N>2 reached through coordinator leads (a holon, a
   team of teams). The operator, 2026-10-17: "I have no strong leaning right now and I don't want
   to select a direction just off of vibes." So the topology question is under research, with a
   skeptic phase, in [the channel-topology evidence below](#evidence-from-the-channel-topology-research-r1-r5). No option is
   preferred until that work reports.

   **The research reported on 2026-10-17. It does not choose a topology.** The full account is
   R5 in [the channel-topology evidence below](#evidence-from-the-channel-topology-research-r1-r5). In summary:
   - **The record layer is the same under every option, and it is no-regret:**
     - a link record that holds a *set* of members, where a pair is a set of two;
     - decisions that every member can read, which first needs decisions to be logged;
     - messages addressed to one reader and filed in the sender's log.

     The board-log format only grows, and a build older than a field ignores it. So a record created as a pair
     and widened later would be misread as a pair. Its shape has to be decided before anything ships, whichever
     topology wins.
   - **Enforced direction (O3) is weakened.**
     - The evidence counts against trees with more than one level (MacNet, MARBLE).
     - The one result that seemed to favour a fixed direction (MAST's ChatDev) turned out to be a supervised
       review loop.
     - The PDFs (R6) suggest MacNet's tree is probably about four agents in two levels, set against a one-level
       star. So "against deep trees" overstates it.
   - **Group channels (O1) and a one-level coordinator star (O2) are close.** The evidence that a hub contains
     errors comes from a hub that checks and combines work. O2's coordinator only forwards. So that evidence
     supports neither option.
   - **The best-supported shape is the skeptic's "split by kind".** The group carries decisions and status, and a
     needs-answer must name one member. Nobody has walked it through every scenario.
   - **What would settle it** is a three-team run with three arms: unaddressed sends, `to`-addressed sends, and
     needs-answer forbidden on the group. It would count double actions and how often a third team needs the same
     decision. It needs a prototype channel, or the file protocol extended to three folders.

   The research found these new questions; none is decided:
   - **Decided 4 as built.** A held message lives only in its sender's log, so resuming the recipient alone does
     not bring it back (`r5_probe_a.py` A5, run). Either resuming a member also restores its linked peers' logs, or
     a held message is also written on the recipient's side. The second runs into the restore's refusal of an id
     another session holds.
   - **Where the link record lives.** It belongs to two or more sessions, so it fits no one session's log.
     The operator, 2026-10-17: "I think sqlite might be worth inspecting. If it's rock solid and helps
     with interesting datastores then why not?" This is under research, with a skeptic phase, in
     [the sqlite-inspection evidence below](#evidence-from-the-sqlite-inspection-research-q1-q5). The scope is a home for facts
     no single session owns (the link record, channel decisions), beside boardlog. Replacing
     boardlog is out of scope.
   - **Decided 3 on a lead with several channels.** Is a decision readable on every channel the asker is on, or
     only on the one it was raised on?
   - **Decided 4's age rule needs an intent applied while every session is idle.** Today `needs_you` changes only
     when an intent is applied.

## Not measured

All of this comes from reading and from the 2026-10-17 run's two message folders. No code was
written for it. The symbols cited were checked by grep on 2026-10-17 and nothing more. Whether a
model uses a peer channel well (answers needs-answer, threads with `re`, raises a decision instead
of relaying one) is unknown until one is built and run.

## Names moved out of approval.py

The text above cites these names in `approval.py`. B5's leaves step
(`planning/2026-11-07-board-and-gate-packages.md`, Order step 3) moved them to
`pptmstr/gate/`; the tool tables went public as they moved. A line number cited
above is `approval.py`'s when the text was written.

| Cited as | Now |
|---|---|
| `approval._REVIEW` | `gate.tools.REVIEW` |
| `approval._BUS_AUTO` | `gate.tools.BUS_AUTO` |
| `approval._AUTONOMOUS_AUTO` | `gate.tools.AUTONOMOUS_AUTO` |

## Names moved by B5's last step

The text above cites these names in `approval.py`. B5's last step
(`planning/2026-11-07-board-and-gate-packages.md`, Order step 4) split what was
left of `approval.py` into `pptmstr/gate/` (`rows`, `reach`, `classify`, `park`)
and deleted it. A line number cited above is the old file's, when the text was
written.

| Cited as | Now |
|---|---|
| `approval.py` | deleted; its parts are `pptmstr/gate/rows.py`, `reach.py`, `classify.py` and `park.py`, beside the leaves |

## Evidence (removed from the tree; in git history at `1513a23`)

The three research bundles this record decided from were deleted from the tree, after the
summaries below were written. `1513a23` is the last commit that touched them; their bytes are
unchanged through `6d89070` (run, `git diff --stat 1513a23 6d89070` over the three directories
is empty):
`planning/2026-10-17-channel-topology/` (R1-R5, `r3_count.py`, `r4_explore.py`,
`r5_probe_a.py`, `r5_probe_b.py`), `planning/2026-10-17-sqlite-inspection/` (Q1-Q5,
`q2_probe.py`, `q5_probe.py`) and `planning/2026-10-18-peer-message-shape/` (M1-M3,
`m1_sites.py`, `m3_checks.py`). To read one: `git show 1513a23:<path>`; to restore a
directory: `git checkout 1513a23 -- <directory>`.

The summaries keep each measured conclusion, its reason, the method and the key figures. The
tag on a figure is the source's own: **run** (the author executed it), **read** (established
by reading), **fetched** or **relayed** (taken from a page or another file, unchecked), and
**inferred** or **model** (the author's reasoning). They were written from the bundles by
reading, and **no figure was re-derived** when they were written, so the summaries are
**relayed** accounts of the sources, not new measurements. Where the bundle's own skeptic
reports (S1-S5), command records and task chat were not in it, they are not here either; their
findings survive only through the "revised" notes. Line numbers and module names in the
summaries are those of the tree measured (`e57b027`), several since renamed.

Other records cite these sections by label: "R4", "R4 §4 item 3", "R3", "R5 finding 13",
"R5 §3 item 8", "Q1 (axioms P1-P14)", "Q5", "M2 (b)", "M2 (e)" and "H+: the pin for `_filed`".

### Evidence from the channel-topology research (R1-R5)

Source: `planning/2026-10-17-channel-topology/` at commit `1513a23`, in git history. Dated
2026-10-17. The code tree read for R1, R4 and R5 is `e57b027` (merge of PR #19, 2026-10-17
16:32:49 -0400; `git log -1 e57b027`, run when this summary was corrected). Tags follow the sources: **run** means the author executed it, **read** means
read in the tree or a file, **fetched** means a WebFetch extraction, **relayed** means taken
from another file unchecked, and **inferred** or **model** means the author's reasoning or
arithmetic under a stated model. Nothing below was re-derived when this summary was written.

Options: **O1** group channel; **O2** pairs plus coordinator leads (convention, forward by
reference, provenance chain); **O3** pairs with enforced parent/child direction; **O4** pairs
plus fan-out ("gang"); **O5** shared board/blackboard; **O6** contract-net allocation. R2
added O5 (R1 had it first) and O6. Axis A is the point that authority and routing are
separate choices.

#### R1: what each topology costs in this code (read only; no code written or run)

- **Question and method.** What does each option cost in the tree? Method was grep, plus Read
  of the cited ranges, at `e57b027`. Sizes S/M/L are R1's own judgement (inferred). R1 did not
  read beyond grep and the cited ranges in `intents.py` bodies, `effects.py` (apart from
  wakes), `ui/inbox.py`, `ui/detail.py`, `ui/fleet_view.py`, `ui/session_menu.py`,
  `app._settle_restore`, `boardlog.restore`, or any test body.
- **Six facts every option meets (read):**
  1. A fact goes to one session's log. A restore refuses a foreign concern
     (`Unplaced.NOT_THIS_SESSIONS`) and an id held by another session
     (`OTHER_SESSION_HAS_ID`). Either makes `Restore.short` true, so that log is never
     appended to again.
  2. Mail never crosses a session. `resolve_role` is session-local and every root is called
     `lead`, so routing has to live in the store snapshot.
  3. No wake crosses a session by design (`store._concern_wake`). Every option breaks this
     on purpose.
  4. A wake for a session that is not running is dropped (`app._send_wakes`,
     `SessionPool.wake`). Held delivery therefore needs a new trigger on resume.
  5. `needs_you` is recomputed only when an intent is applied, and no intent is a timer (44
     intent classes). An age rule needs a periodic intent carrying `now`, or a draw-time test.
  6. Decisions are not in the board log (`model.Decision` docstring; `boardfacts.outcomes`
     returns `()` for decision intents). Channel decisions would not survive a restart.
- **Revision (S1 finding 1, via the `r5_probe_a.py` run).** The consequence R1 drew from
  fact 1 was too wide. A message filed in its sender's log alone triggers neither refusal.
  What fits no session log is the link record, not the messages. Core cost for messages drops
  toward M. The link record's home stayed unsettled, and L if it needs its own root. The
  revision exposed two costs:
  - a thread is whole only when every sender's session is resumed (2 for a pair, N for O1);
  - a held message in the sender's log is invisible to a resumed recipient (probe A5).
- **Shared core by piece (sizes).**

  | Piece | Size |
  |---|---|
  | Channel record, message record | M each |
  | Store stamping, "answered" (derive, do not store), wake on delivery, channel name as a path component | S each |
  | Gate (`send_to_peer` in `_REVIEW`, `read_peer_messages` in `_BUS_AUTO`), task provenance, channel decisions | S |
  | Held delivery on resume, NEEDS YOU age kind (sixth `ObligationKind` plus timer), UI | M |
  | Persistence (channel-keyed log root and restore) | L, revised to link-record-only |

  Bus tool names are pinned in three lists (`tests/test_bus.py` twice, `tests/test_templates.py`
  once). A new
  `Task` field must ride a record or be listed as left out, or `tests/test_boardlog.py` fails.
- **Per-option delta (inferred sizes).**
  - **O1:** M with fixed membership, L once members can join or leave. Join and leave touch
    who owes what, history access and the restore check. Read, answered, the needs-answer
    count, the wake target and NEEDS YOU rows all become per reader. `_FIELD_TYPES` has no
    map type, so receipts need one record per read.
  - **O2:** M. It adds a `Forwarded` record, a `forwarded_from` chain and a
    `forward_peer_message` tool in `_REVIEW`.
    - Readability would have to follow forward edges, which breaks "discovery is the link".
    - Decided 3 reaches one hop only.
    - A forward can dangle across logs; `Concern.task_id` already tolerates dangling ids.
    - Two operator approvals per A->C->B on reviewed rungs. Revised (read): the extra park
      holds only when C is reviewed. C on AUTONOMOUS releases C's whole review list (`Edit`,
      `Bash`, `Agent`), so that is free only for a coordinator that does no work of its own.
  - **O3:** S on top of O2 (a direction field, a refusal on a second parent or a cycle). It
    strains the charter, which becomes one-directional. Revised (read, finding 13): a field
    added later is ignored by an older build, so it is format-safe but not behaviour-safe.
    Only a new record kind is noticed (`Unrecognised`, board short).
  - **O4:** S-M. It needs a gang record and a `send_id`, and K copies mean the body is logged
    K times (bounds: `MAX_RECORD_BYTES` 1 MiB, `bus.MAX_TEXT_CHARS` 24,000), which costs disk,
    not correctness. One park covers all K, and an edit in flight applies to every copy. What a gang means when a channel is unlinked was left unsettled.
  - **O5:** noted, not costed. Relayed costs are fleet-wide task ids, a cross-session
    dependency that "reads as missing", and `Task.dependency` resolving only on its own board.
- **Invariant matrix.** The core breaks the one-session-log rule (revised to the link record
  and decisions only), the no-cross-session-wake rule, session-local roles, the dropped wake
  for an absent session, and apply-only `needs_you` (for the age rule). It strains
  `decisions_readable_by`, unlogged decisions and the one-obligation-per-record key.
- **Could not establish by reading:**
  - whether a channel log can be restored with no session resume driving it;
  - whether proposal item 5 means decisions must persist;
  - what "answered" means with more than one reader;
  - whether a model forwards, replies to all, or loops;
  - the draw-time cost of per-reader rows (relayed ~275 us per intent with 16 decisions open).

#### R2: prior art (fetched; later checked against PDFs)

- **Question and method.** What does prior art say about multi-party and hierarchical
  coordination? R2 numbers its sources S1-S21, plus Brooks, span of control, Conway and Team
  Topologies; its pages were fetched with WebFetch (a small model's extraction, quotes capped at
  about 125 characters), except S12 and S13, whose quotes come from the author's own `pdftotext`. **R6** then ran `pdftotext` on MAST (2503.13657v3), the
  scaling paper S2 (2512.08296) and MacNet (2406.07155v3), searched by phrase, not read cover
  to cover. The two holonic PDFs (S12, S13) were `pdftotext` (run) from the start. MARBLE (S5)
  and S6 were never downloaded and stay fetched/relayed. R2 recommends nothing.
- **Transfer gap (inferred).** Every LLM source studies agents inside one task, mostly 1-10
  agents, without human gates. No source studies coordination between teams of agents.
- **Key figures and what each came to.**
  - **S1 MAST** (E; 1600+ traces, 7 frameworks, 14 modes):
    - Inter-agent failure rates are small: FM-2.4 withholding 0.85% (Figure 1 prints 0.80%),
      FM-2.5 1.90%, FM-2.1 2.20%, FM-2.2 6.80%, FM-2.3 7.40%.
    - Termination and verification failures are larger: FM-1.3 15.7%, FM-1.5 12.4%, FM-3.3
      9.10%.
    - ChatDev ProgramDev-v0 went 25.0 / 34.4 / 40.6 (baseline / prompt / "topology"), and
      HumanEval 89.6 / 90.3 / 91.5. The DAG->cyclic change is a supervised review loop
      ("terminates only when the CTO agent confirms ... only superior agents can finalize").
      The paper's own section 4 calls it a verification step (+15.6). So it is not evidence
      against directed links (withdrawn as evidence against O3).
  - **S2 scaling paper** (E; 1-4 agents):
    - Error amplification: independent 17.2x, decentralized 7.8, hybrid 5.1, centralized 4.4,
      single agent 1.0. The main effect is not significant after controls (beta 0.014,
      p 0.658).
    - Overhead runs from 0% to 515% (independent 58, decentralized 263, centralized 285,
      hybrid 515; turns 44.3 vs 7.2).
    - The hub's 4.4x comes from an orchestrator that cross-checks and aggregates ("enforcing
      validation bottlenecks"); the PDF credits peer debate with similar verification. No
      human is in the setup. O2's forward-by-reference coordinator is not this mechanism, so
      S2 is weighed for no option.
  - **S4 MacNet** (E), Table 1 Quality: Random .6522, Mesh .6316, Star .6267, Chain .6078,
    Tree .6015, Layer .5629.
    - Per-cell values and daggers match the PDF. The claim "reproduces every Quality cell to
      4 places" was too strong: Star and Layer are exact half-ties rounded in opposite
      directions, so cells agree within 0.00005 (run, `bc`).
    - Star and Tree are not significantly different from Chain on Quality.
    - "Mesh > tree > chain" is about families; star plus tree averages .6141, above Chain.
    - Layer's wiring is not stated, so it maps to no option.
    - Every MacNet topology is a DAG with a critic per edge and artifact-only propagation
      ("prevents global broadcasting"), so "mesh" is not a shared channel. The default is
      "approximately four nodes" built from "binary trees". The PDF does not say Table 1 uses
      that default; if it does, "Tree" there is two levels deep against a one-level Star, and
      "deep" means more than one level, not many.
    - AgentVerse's "context explosion beyond thirty agents" is tied to a star-reducing system
      and moved off O1.
  - **S5 MARBLE** (fetched): star and graph give similar task scores. The multi-level tree was
    worst; its star consolidates, which O2's forwarder does not.
  - **Other sources:**
    - S3 (sparse debate topologies match dense at lower cost; against O1 as default).
    - S6 (hierarchy lost 5.5% vs 10.5% and 23.7%; an Inspector agent recovers up to 96.4%).
    - S7 (conformity to numerically dominant groups; against O1 only).
    - S8 (blame attribution is hard in any topology: 53.5% agent, 14.2% step).
    - S9 (blackboard, a single paper, weak).
    - S10 (Anthropic multi-agent research: orchestrator-worker, ~15x tokens, "game of
      telephone", remedy is references).
    - S11 (Anthropic, "Building effective agents": neutral on topology; add structure only
      when a measurement says to).
    - S17 (Cognition: share traces; against O4).
    - S18 (AutoGen group chat needs a turn-taking manager and a loop cap: "25 messages").
    - S19-S21 (LangChain, OpenAI handoffs, A2A: pairwise).
    - S12-S13 (holonic: staff holons advise; dynamic holarchies have uncosted "nervousness").
    - S14-S15 (Erlang enforces hierarchy on supervision, not messaging, which is Axis A).
    - S16 (contract net).
    - Brooks, span of control, Conway, Team Topologies (modes are defined between two teams;
      permanent multi-team collaboration is a trap).
- **Withdrawn or moved after R5/R6.**
  - Hub-contains-errors for O2 and for O1's "7.8x against": withdrawn.
  - DAG->cyclic against O3: withdrawn.
  - "Layer lowest" against O3: withdrawn.
  - Dense beats hub for O1: gone. What remains is evidence against multi-level trees, which
    hurts O3 and multi-level O2 more than a one-level star.
  - "Deep" read as "more than one level", conditional on Table 1 using the default four-node
    binary-tree topology (the PDF does not say so).
  - Context explosion moved off O1.
- **Not settled.**
  - No source compares O2 (convention) with O3 (enforced) directly.
  - No source measures holarchy bottleneck or latency.
  - S3, S6, S7, S8 and S9 are abstract-only; S5 and S21 were read only to char 100000, and S2's
    page was too, until R6 searched its whole PDF (`pdftotext`, by phrase). S1 was read in two
    parts, so its middle may hold topology content no one quoted. No figures were read: MARBLE's
    per-topology numbers are in a plot.
  - LangGraph's rationale for nested supervisors was not obtained (404/redirect).
  - The "Recalled" items (Smith 1980, Armstrong thesis, Koestler, Graicunas) carry no weight.

#### R3: what the 2026-10-17 file-protocol run measures (run, `r3_count.py`, plus read)

- **Question and method.** What did the file-protocol run between the pptmstr lead and the
  holond-brand lead actually do? Folders read: the pptmstr outbox
  `ui-rework/shots/lander/outbox/` and the brand `/home/wreel/holond-brand/.concerns/`.
  - `r3_count.py <outbox> <.concerns>` uses file mtime as the clock, never the typed name
    stamp.
  - It parses each protocol filename and the `re:` / `needs-answer:` headers.
  - It computes counts per side, name-stamp versus mtime skew, reply latency (any reply,
    ack-only, first other-side write, turn gap, needs-answer threads), crossing candidates (a
    message whose `re:` does not name the other side's newest prior message; likely crossing
    at <=120 s gap), and an extra-hop cost model.
  - Message class and party tags come from a hand-set `CLASSIFY` table (read, one reader,
    never second-checked). The script prints a keyword scan beside it and lists
    disagreements.
  - Run twice at 17:25 EDT with identical output. The R5 non-ack section was run at 17:52 EDT
    (twice, identical).
- **Figures (run).**
  - 41 messages (pptmstr 23, brand 18; 15 needs-answer: 10 and 5) from 12:07:24 to 16:00:41,
    233.29 min. The plan's 35 (21 and 14) was a mid-run count, exact up to 15:04:15.
  - One pre-protocol handoff (09:47:29). 11 builder `*--result.md` files landed in the brand
    folder (12:42-15:40; the false-wake source); none in the pptmstr outbox.
  - Name stamp minus mtime: pptmstr -127 / +65 median / +122 min; brand -6 / 0 / +6. 39 of 41
    positions differ between name order and mtime order. The error runs both ways.
  - Latency in minutes (median / p90 / max):
    - first reply naming a needs-answer, n=15: 0.71 / 1.81 / 1.90;
    - any `re:` reply, n=38: 1.15 / 27.64 / 199.40;
    - ack, n=7: 0.61 / 0.89 / 0.89;
    - first non-ack reply naming a needs-answer, n=14: 0.84 / 25.90 / 27.64;
    - turn gap, n=29: 0.78 / 8.98 / 18.48.
  - The 15 needs-answer replies sum to 12.9 min. Turns: 30. One side never wrote more than two
    messages in a row.
  - Revision: `T1350` has no non-ack reply. `T1353` and `T1503` got acks at 0.74 and 0.89 min
    but their first substantive reply was the delivery 25.9 and 27.6 min later. So "every
    needs-answer answered within 1.9 min" is wrong; it holds for acknowledgements and
    rulings, not for work requests. An "answered" derived as "a reply with `re == id`" would
    let an ack discharge a needs-answer; under O2 a coordinator's ack would discharge A's
    question before B answered.
  - Crossings: 8 flags, 3 inside the 120 s window. Reading settled it (read): only `T1520` vs
    `T1350` (4 s) is a real crossing. `T1355` and `T1353` are not. The plan's "twice crossed"
    is wrong; a second may have looked like one only when ordered by name (not verified).
  - The brand side's names are right only to within +-6 min, not in order (read): it named a
    file `T1355` at 13:52:15, then `T1353` at 13:53:30, and the later file calls the earlier
    "my 13:55 reply". This pair is what "What the file protocol did" means by "even the brand
    side's names put two of its messages in the wrong order". pptmstr's names also run behind the clock (`T1000` was
    written at 12:07), so "up to 2 h ahead" is half the picture.
  - Classes (read): pptmstr 4 request / 9 answer / 0 approval / 9 status / 1 other; brand
    6 / 1 / 9 / 3 / 0 (18 messages plus the handoff). Work flowed one way, brand to pptmstr.
    pptmstr's 4 "requests" asked for rulings, never work.
  - Parties: 37 of 42 messages carry a non-lead party. Founder/operator is one person (the
    plan says so; `T1212` uses both names). 19 messages involve them (13 relayed in, 7 handed
    on). Builders appear in 20 (10 in, 10 out, all out from pptmstr). An investigator appears
    once. 5 requests rest on a relayed yes. Every one of pptmstr's 7 acks says the message
    went on to a builder.
  - **Conclusion (inferred):** there were extra parties, but every one sat above both leads
    (the human, reachable by both directly) or below one lead (its builders). No third peer
    team appeared, so the run is direct evidence for Decided 3 and proposal item 7 and is no
    evidence for or against N>2 peer topology.
  - Hop cost model (run, under a stated model): an ack, as the nearest act to a forward, has
    median 0.61 and p90 0.89 min. One coordinator adds 2 hops, +1.22 / +1.78 min, against a
    direct round trip of 0.71 / 1.81. That roughly triples the median (about 0.7 to about 1.9
    min). Across 15 threads it is +18.2 / +26.8 min against a 233-min run (about 8%,
    inferred). Excluded: queueing (turn-gap p90 9 min), polling, and operator park time.
- **Caveats.**
  - One run, two leads, one human, one machine, client/supplier (one-way) traffic.
  - `watch_dir.sh` polls every 20 s by default; the interval each side used was not recorded.
  - mtimes are trusted: the protocol says never edit, and the script cannot detect an edit.
  - The script uses local zone (EDT).
  - Not measurable from the folders: the plan's "about 20 re-arms", its "three false wakes",
    and human response time to relayed approvals.
  - The brand folder was still growing, so a later run counts new messages (the script
    prints `unclassified`).

#### R4: every option through every scenario (run `r4_explore.py`; the rest model/inferred)

- **Question and method.** How do O1-O6 behave across scenarios S-a to S-l, and which does
  the evidence lean to? R4 re-checked R1's citations, re-ran `r3_count.py` (same figures),
  and re-fetched the S2, S18 and S1 quotes.
  - `r4_explore.py` is stdlib only and reads and writes nothing. Output was byte-identical
    across two runs. It computes counts under a stated model, not agent behaviour, using R3's
    constants: hop median 0.61 / p90 0.89 and direct round trip 0.71 / 1.81.
  - Section 1 (x1) enumerates the joint per-reader states of a needs-answer (held,
    delivered, read, answered) and the any-versus-all ambiguity.
  - x2 counts sends, wakes and hops as N grows (broadcast and leaf-to-leaf).
  - x3 and x8 are definition tables, not computations.
  - x4 counts parks per rung assignment.
  - x5 enumerates interleavings of check-then-reply for k recipients, unguarded and with a
    first-answer-wins guard (`replay` was factored out by R5).
  - x6 counts forward-on-receipt copies on cyclic graphs under three rules.
  - x7 counts team pairs cut off when one lead is down.
  - x9 counts reply-all wakes per round.
  - x10 derives latency from hop count.
- **Key figures (run unless noted).**
  - x1: any/all ambiguity grows as 4^(N-1) joint states (6 of 16 at N=3). O1 and O4 share
    the identical state space. The lean dissolves it via per-reader "answered".
  - x2: O1 wakes 2(N-1) per leaf-to-leaf exchange, unless sends are addressed. O2-mesh needs
    N(N-1)/2 links (66 at N=12).
  - x4: direct pair parks = [A] + 2[B], range 0-3. Through a coordinator it is [A] + 2[C] +
    2[B], range 0-5. A reviewed coordinator adds 2 parks per exchange whatever A and B are.
  - x5: double answer in the checks-first subset is 4/4 (k=2) and 36/36 (k=3). Unguarded over
    all interleavings: 4/6 and 72/90. A guard removes doubles (0) but leaves wasted turns
    (4/6, 72/90). Neither stops both recipients acting; that needs a take, as `claim_task` is
    for a task. O4 gives k answers by construction.
  - x6: on a tree, star or triangle-free graph all rules agree. On a triangle naive
    forwarding is unbounded (>= 10,000), a provenance chain gives 4, and a seen-set gives 4.
    On a mesh of 7 it is unbounded / 1956 / 36. A per-lead "forward an id at most once" rule
    bounds copies at 2*links - (leads - 1) (the script asserts this on every graph).
  - x7, N=9: O2-star coordinator down cuts 36 of 36 pairs; O3 tree (b=3) root down 27 of 36;
    a mid coordinator down 21 of 36; any lead down in a mesh, O1 or O4-mesh cuts 0.
  - x9: a reply-all round is N(N-1) wakes for O1 and O4-mesh (42 at N=7) and N^2 for O2-star.
    The N^2 assumes C forwards every reply to everyone; R5 notes that a turn-taking C that
    aggregates is about 2N, so x9 overcounts O2.
    `WAKE_WINDOW_S` is 2 s (read), so coalescing rarely merges R3-scale turns (0.4-1.9 min).
  - x10 latency (median, model): O1 / mesh / O4 0.71 min. O2-star 1.93 min. Tree N=9 4.37 and
    N=27 6.81, using the farthest pair, which is worst case for trees against a constant for
    O1. Queueing and operator park times are excluded.
- **Scenario findings.**
  - **S-a** (one decision, three teams): O1, gang-scoped O4 and O5 give 1 answer and 0
    relays. O2-mesh gives N-2 relays or N-1 answers. O2-star and O3 give N-1 relays unless a
    forwarded-decision record exists, since Decided 3 reaches one hop.
  - **S-b** (leaf-to-leaf request): O1 wakes bystanders; O2-star takes up to 5 parks and 4
    messages.
  - **S-c** (double answer/action): see x5 above. Revised by R5/R7 below.
  - **S-d** (death or restart): messages restore from sender logs with no new root (probe A);
    a thread is whole only when every sender is resumed.
  - **S-e** (join/leave): O1 is M with fixed membership and L with join/leave (history
    question); O2-mesh costs N links per join; O3 refuses a second parent; O6 costs nothing.
  - **S-f** (gang groups of 4 and 5): O2-mesh needs 20 links; O3 refuses peer coordinators as
    a cross-link, forcing a new root and 2 more hops each way.
  - **S-g** (coordinator dies or is slow): revised (read) to say 36/36 reads worse than it is
    in one window. The operator can link A-B directly, and Decided 4 surfaces needs-answers
    to C. But A's messages to B via C were never sent, so nothing surfaces for them.
    Uncounted costs: context loss through `CompactionObserved`, tokens per hop, queueing.
  - **S-h** (mixed rungs): O1 reaches N-1 on one park and cannot be partly gated; a reviewed
    coordinator's rung governs routing for others, which is the coupling Decided 1 rejected.
  - **S-i** (vertical relay), **S-j** (reply-all and no termination; no option has a loop
    cap), **S-k** (forwarding loops), **S-l** (withholding through a relay; FM-2.4 0.85%,
    transfer unknown).
  - **Axis A** (read): a message carries no authority in any option. Authority sits with each
    board's rung and the operator (Decided 1-2, proposal item 3). So O3 loses most of its
    "for" evidence, because Erlang and S6 argue for authority hierarchy, not routing
    enforcement. Then O3 equals O2 plus loop-freedom, bought at the cost of S-f and S-g.
- **Judgement (R4's own, not evidence) and its revisions by R5.**
  1. Decided 3 reaches one hop under O2/O3, so relayed authority (failure 2) returns for a
     third team. Weakened: R3's relays all crossed one pair, and the third-team frequency is
     unknown. The real discriminator is Decided 3's scope on a lead with several channels.
     Under "readable on every channel the asker is on" a coordinator-raised decision has 0
     relayed answers. Also, decisions are not logged, so any channel-readable decision
     vanishes on restart, and logging decisions is a prerequisite under every option. R4's
     S-a table and `r4_explore.py` x3 disagreed (the row "0 relays if the root raises"); the
     script row was corrected, the only output line that changed.
  2. The gate already validates: reason replaced, conclusion kept. The operator's gate is a
     one-send content review, not S2's cross-check-and-aggregate. A forwarding coordinator is
     not S2's mechanism on any rung, and the "AUTONOMOUS favours O2" reversal is withdrawn.
     "+2 parks" is the cost of a working, reviewed coordinator only.
  3. O3's enforcement buys loop-freedom, and a per-lead seen-set buys the same for O2
     cheaply. R4 would not build O3.
  4. O1's real problems are double action on simultaneous wake, the any/all question, and
     bystander wakes. Remedies in-tree are a take on a needs-answer, an optional `to` subset,
     and "answered" derived per owed reader. These also apply to O4 (same state space).
  5. Format: the member-set link record is no-regret. A pair record widened later is silently
     misread by an older build (it ignores unknown fields; an unknown kind is noticed). It is
     not evidence for O1.
  - **Lean (restated by R5).** It is no longer "O1-shaped". With `to` on every needs-answer
    and per-reader "answered", an O1 send is K single-reader records, which is O4's shape.
    The distinctive, supported parts are the member-set link record, decisions readable by
    membership, one link act for N leads, and addressed messages filed per sender. Membership
    is fixed at link time (R1's M). Coordinator leads stay possible by convention.
  - **Reversal conditions:**
    - a three-team run where addressed sends and the take do not stop double action or
      storms;
    - evidence that N>2 traffic is almost all vertical;
    - operators finding a coordinator's parks valuable as inspection (S6's Inspector);
    - a measured conformity effect (S7) on a shared thread.
- **R4 section 4 unknowns, with the cheap experiment each would need:**
  1. Do leads double-act on one needs-answer? A three-session hand-built group, 10 "one of you
     do X" messages, counting double declarations with and without a take-first instruction.
  2. How much N>2 traffic is peer rather than vertical? The same run, classified with
     `r3_count.py` extended to three folders.
  3. Coordinator queueing delay (a star of one coordinator and three leaves).
  4. Operator response time to a park.
  5. Does a joiner need history? (add a fourth team after an hour).
  6. Whether channel decisions must persist.
  7. Restoring a channel log without a session resume.
  8. R3's classification has one reader.
- **Not run or checked.** No agent behaviour; latency excludes queueing and parks; R1's sizes
  and R3's classification not re-checked; no code under `pptmstr/` written.

#### R5: answering the skeptic S1 (15 findings; items A-H), plus R6 and R7

- **Question and method.** Which of S1's 15 findings stand? Revisions were made in place with
  old text struck through. Findings 1, 2, 3 (partly), 5 (a, c), 6, 7 (one sub-point refuted),
  8, 10, 11, 12, 13, 14, 15 were accepted; 4 and 9 were accepted in part.
- **`r5_probe_a.py` (run, ~17:55 EDT, twice; identical apart from a random session id).** It
  posts a concern from session A's lead to session B's lead through `store._apply`, derives
  the facts with `boardfacts.outcomes`, writes them to a temp dir with the real
  `BoardWriter`, then restores with `boardsync.find` plus `BoardRestored` into a fresh
  `Store`. It asserts each claim and prints what it saw. Results:
  - **A1/A2:** `Posted` and the `Delivered` for B's read both carry A's `session_id` and go
    to A's log; B's log directory is never created.
  - **A3:** restoring A's log with B's root present places the concern with recipient B's
    lead, `DELIVERED`, `delivered_at` set; `unplaced == ()`, `short` False, `adoptable` True.
  - **A4:** undelivered, the message is in `inbox_of(B lead)` after A's restore.
  - **A5:** if only B is resumed, the message is not in the store (`NoLog`, empty inbox).
  - **A6:** restoring A with B's root absent still places it and is adoptable.
  - Pinned already in `tests/test_boardfacts.py`:
    `::test_another_sessions_agent_is_written_as_its_own_sessions_and_restores_as_itself` and
    `::test_one_read_is_recorded_in_the_log_of_each_session_it_took_mail_from` (read).
  - **Caveat:** the address was made in the store, since no bus tool can name another
    session's lead. This tests the record and restore, not routing.
- **Verdict.** Net effect: against O3 unchanged or stronger. O1 against a one-level O2 star
  is closer than R4 said. "Double action is certain" falls to "possible, rate unknown". The
  best-supported shape is the skeptic's **split by kind**: the group carries decisions and
  status; a needs-answer is addressed to one member. It was never walked through every
  scenario.
- **Other re-checks (read).** Code citations hold with lines drifting by a few.
  - Finding 12: `_apply(snap, intent, now)` already carries `now`, so what is missing is an
    idle-time intent, not a clock read in the reducer.
  - Finding 15 citations: `decisions_readable_by` model.py:2798, `_woken` store.py:2091,
    `_concern_wake` :2099, `WAKE_WINDOW_S` app.py:1101, `_send_wakes` :1124,
    `_AUTONOMOUS_AUTO` approval.py:233, `spec.resume` app.py:2460.
  - Finding 5(b): `AgentSession.wake` calls `client.query` with no idle check; SDK 0.2.167's
    `query` only writes one JSON line to the CLI's stdin.
- **R6 (run, `pdftotext` on three PDFs).** Items C, D and G all **matched**; no R5 withdrawal
  was reversed. Differences, none load-bearing: FM-2.4 0.85% (body) vs 0.80% (Figure 1);
  "ProgramDev" vs "ProgramDev-v0"; the Quality-column rounding noted in R2. Findings 3 and 8
  were strengthened. It was not a cover-to-cover read.
- **R7 (read of a run the operator made; item B).**
  - **`r5_probe_b.py` computes:** one `ClaudeSDKClient` on `claude-haiku-4-5` with `Bash`
    allowed and the bypass permission mode. Turn 1 asks for `sleep 25`, a second `query()` is
    written at 6 s, and every message is printed with elapsed time. The question is
    interrupted, folded in, or queued.
  - **Result:** the second `query()` was **queued as a turn of its own**. Turn 1 ended
    `success` at 11.2 s without answering it, and `SECOND` followed under a second
    `ResultMessage` at 12.3 s.
  - **Caveats:**
    - Turn 1 made no tool call (the model refused the sleep), so only the mid-generation case
      was tested.
    - A wake during a tool call, which is the common case for a working lead, is untested.
    - It is one sample, on haiku.
    - The `SystemMessage` frames are opaque.
    - Output was read from a copy, `/tmp/claude-1000/r5_probe_b.out` (540 bytes).
  - **Effect:** for a mixed idle/busy pair, double action is less likely than the checks-first
    subset assumed, and the cost moves to latency. Two idle recipients woken together still
    check together, nothing measured says a lead checks before acting, and the idle one must
    act inside the busy one's remaining turn. It is not shown to be rare.
  - **Item B'** (second prompt during a real tool call, a python `time.sleep(25)` and a
    `tool_started` event) was written as a diff, passed `mypy --strict` and `black`, and was
    not run. It needs at least 3 runs, once on the leads' model.
- **Item H** (three-lead experiment) was never run: it needs a channel prototype or the file
  protocol extended to three folders. Arms: unaddressed, `to`-addressed, needs-answer
  forbidden on the group. It would count double declarations and how many recipients were
  mid-turn.
- **R5 §3, "What remains unsettled, and what would settle it" (eight items; "R5 §3 item N"
  cites this list).** Each names the experiment or ruling that would settle it:
  1. Whether a mid-turn wake interrupts, folds in or queues (item B). It decides whether
     simultaneous checks are the common case. Settled in part by R7 (mid-generation only).
  2. Whether leads double-act on one needs-answer, and whether they honour `to` (item H, R4 §4
     item 1): three leads on a hand-built group, 10 "one of you do X" messages, in three arms
     (unaddressed; `to`-addressed; needs-answer forbidden on the group), counting double
     declarations and how many recipients were mid-turn at delivery. It needs a channel
     prototype or the file protocol extended to three folders.
  3. How often a third team needs the same decision (S-a's frequency, which Judgement 1 rests
     on): the same three-team run, classified with `r3_count.py` extended to three folders.
  4. Decided 3's scope on a lead with several channels (it flips S-a for O2-star): a rule, not
     a measurement; went to Decided 12.
  5. Where the link record lives: a link-keyed root with its own restore, or a copy in each
     member's log with a reconciliation rule; settle by reading `app._settle_restore`,
     `_open_board_log` and `BoardWriter.adopt`, then a prototype; went to Decided 9.
  6. A held message whose sender is not resumed (probe A5): a decision, either that resuming a
     member restores its linked peers' logs read-only, or that a held message is also written
     to the recipient's side (which reopens fact 1, `OTHER_SESSION_HAS_ID`); went to
     Decided 6.
  7. `pdftotext` of MacNet, MAST and S2 (items C, D, G), to upgrade the quotes from fetched to
     run: done as R6.
  8. **Coordinator queueing and context loss** (finding 9): "Unmeasured in every direction".
     It is settled by R4 §4 item 3's star experiment (a coordinator and three leaves), "with
     `CompactionObserved` counted on C".

#### What cannot be re-derived from the tree (channel-topology)

- **R3 and everything built on it** (the 41-message count, name-stamp skew, latencies,
  crossing reading, party counts, hop-cost model) depended on file mtimes in two folders: the
  ui-rework worktree `shots/lander/outbox/` and `/home/wreel/holond-brand/.concerns/`. That
  state is outside this tree and was still changing; a re-run counts new messages.
  `r3_count.py` also holds the hand-set `CLASSIFY` table, which cannot be re-checked without
  the messages. The "first-reply" and non-ack figures, the crossing reading and the party
  counts are lost with them.
- **R2's "fetched" quotes** came from pages at 2026-10-17. Only S1, S2 and S4 were checked
  against PDFs the operator downloaded (`cmd-20261017T215124Z-f6123d05941f`); S5, S6 and the
  other pages were not. The PDFs and `pdftotext` output were not kept in the tree.
- **R7's probe B output** was read from `/tmp/claude-1000/r5_probe_b.out`, copied from
  `cmd-20261017T215346Z-89b77062475b`. The command record was unreadable to its reader, and
  the one-run, one-model, mid-generation result is not repeatable from the tree.
- **R1, R4 and R5's code citations** (line numbers) are for the tree at `e57b027` and have
  since drifted (B5 moved `approval.py` into `pptmstr/gate/`; `pptmstr/requests.py` was
  deleted 2026-12-02).
- **Scripts that can be rerun at the old commit.** `r4_explore.py` (stdlib only,
  deterministic) can be rerun at `1513a23` or anywhere; it reads nothing from the tree.
  `r5_probe_a.py` imports `pptmstr.boardfacts`, `boardlog`, `boardsync`, `intents`, `model`
  and `store._apply` and writes to a temp dir, so it runs only against the tree as of
  `e57b027` (or later where those names still exist). `r5_probe_b.py` needs the logged-in CLI,
  network and `claude-agent-sdk` (0.2.167 was read). `r3_count.py` needs the two folders,
  which are gone or changed.

### Evidence from the sqlite-inspection research (Q1-Q5)

This replaces `planning/2026-10-17-sqlite-inspection/` (Q1-Q5 write-ups, `q2_probe.py`,
`q5_probe.py`), which stays in git history at `1513a23`. Q1 and Q5 ran at tree `e57b027`
(branch `feat-inter-team-linking`) on 2026-10-17 and 2026-10-18. Every probe figure below
is **run** (the author executed it); **read** means read from the tree; **fetched** means
WebFetch on 2026-10-17 (a small model's extraction of the page, so relayed-grade). The
machine was Debian 12, CPython 3.11.2, SQLite 3.40.1, ext4. The question was a home for
facts no single session owns (the link record, channel decisions) beside boardlog.
Replacing boardlog was out of scope. Every `boardlog`, `boardsync` and `BoardWriter` name
below is the pre-rename spelling the research cited, with `e57b027`'s line numbers. None of
this was re-derived when the bundle was removed.

Candidates: **H1** SQLite file beside boardlog; **H2** a channel-keyed log in boardlog's
format; **H3** a config file for the link; **H4** a copy of the link in each member's
session log; **H5** per-party directories in `requests.py`'s shape; **H6** a channel
decision filed in its asker's log (decisions only); **H7** SQLite as a rebuildable
projection of the logs (Q4; from a WebSearch lead, not opened).

#### Q1: fit against boardlog's recorded properties (read; one run)

**Method.** Read `boardlog`, `boardsync`, `brief`, `sessionfile`, `settings`, `requests`,
`app`, `store` and `STYLE.md` at `e57b027`. Scored H1-H6 against the property list below
as **K** (keeps it), **E** (needs an equivalent built) or **L** (loses it). One scratch
probe (run): appended a record under `boards/channels/brand-ui/` and ran
`boardsync.migrate`; wrote an unknown kind `channel-linked` into a session log.

**Axioms P1-P14** (what the wiring promises; cited by name elsewhere):
- **P1** An append never overwrites. `os.link` refuses an existing name atomically; the
  loser takes the next ordinal.
- **P2** A record is whole or absent: temp file, linked complete; the newline terminator
  means no proper prefix decodes. A write over `PIPE_BUF` is not atomic, so one growing
  file is ruled out.
- **P3** A read is a consistent prefix: the directory listing is the prefix; a read stops
  at the first missing or undecodable ordinal; an append never fills a gap.
- **P4** Two writers lose no record, and they are not one history: a record no single
  reducer could have appended marks its task or concern `contested` (it and later ones
  about it stay unapplied). Stated limit: interleavings each allowed in turn are not
  detected.
- **P5** The log holds applied outcomes, not requests; a restore is a pure, total fold
  over facts.
- **P6** The format only grows. A field is added with a default that claims nothing; a
  fact is a new kind. An older build reads an unknown kind as `Unrecognised` (board
  `short`) and ignores an unknown key.
- **P7** A log says when it is only a prefix (`RecordingStopped` makes the board `short`).
  Limit: a stop that also refuses the marker leaves nothing behind.
- **P8** Durable before named: `fsync` before the link; the directory entry is not flushed.
- **P9** A read is bounded, never raises, never waits (`MAX_RECORD_BYTES`, non-blocking
  open, regular files).
- **P10** The key is the session id and the directory is a parameter; an id that is not
  one directory name gets no directory.
- **P11** Nothing is in the snapshot and nothing reads a clock; times are wall-clock on
  disk, rebuilt as monotonic per restore.
- **P12** (boardsync) Nothing is appended behind a history the store does not hold: the
  first record goes only to a log that was `adopt`ed or is empty; a short restore is never
  adoptable.
- **P13** (boardsync) One writer thread per process, records in submission order, never on
  the draw thread (`BoardWriter.submit`/`_run`, boardsync.py:557-573, 650-669). The
  guarantee ends at the process.
- **P14** (boardsync, operator) The log can be repaired by hand with pptmstr closed: one
  small numbered JSON file per record; nothing in pptmstr deletes a log.

**Findings on the premises.**
1. H2's suggested path `boards/channels/<name>/` is wrong (run). `boards/` is
   `boardsync.legacy_root()`; `migrate` renames every entry whose name passes the
   session-id rule into `sessions/<name>/board` (`app.main` runs it on every recorded
   start). The probe moved `channels` and left the log at
   `sessions/channels/board/brand-ui/00000000.json`. `sessions/` is one directory per
   session id. Any on-disk home needs a **third root** under `config_dir()`. Revised after
   Q4-J (run): a SQLite file under `boards/` (`channels.db`, `-wal`, `-shm`) each come back
   `Left("it is not a directory")` and `_migrate_board_logs` warns at every recorded start;
   under `sessions/`, `sessionfile.listing` skips a file but lists a `channels/` directory
   as a session.
2. A channel decision has an owner: `Decision.asker` (`Decision.session_id` is `asker[0]`).
   "Belongs to no session" is true of who may read it, not who raised it. This produced H6.
   The link record is the operator's act, has no asker, and is not reached by H6.
3. No decision is logged today under any candidate (`boardfacts.outcomes` returns `()` for
   all five decision intents; `model.Decision` says "does not survive a restart"). Every
   candidate pays for a decision record and restore; they differ only in where.
4. The unknown-kind probe (run): `channel-linked` in a session log restores as
   `Unrecognised`, board `short`. This is the P6 behaviour H4's older-build cost depends on.

**Scoring (summary).** H2, H4 and H6 keep P1-P10 because they are boardlog. H2's costs:
P12 keyed by channel, a new restore path, a third root. H4's: reconciliation across copies
(P4), and a stale copy whenever a member is not running (no `board_logs` entry, so the
observer drops its copy; P12 forbids writing to an unadopted log). H6's: reaches decisions
only. H1 can supply P1-P9 equivalents only as an append-only fact log with a kind column
and a stop row; as a current-state table it loses P4, P5 and P6's "short" (an older build
never selects a new table, so the fact is silent). H1 also changes P9 (readers can wait on
locks) and loses P14 (no `sqlite3` CLI on this machine, `command -v` printed nothing). H3
loses P1, P4, P5, P7 for the link (`settings.save`/`sessionfile.update` are rename-over,
last writer wins, `settings.save` swallows `OSError` and does not `fsync`), acceptable only
if the link has no history; whether widening, unlinking and charter edits are history was
left a product question. H3 cannot live in `settings.json`
(`tests/test_settings_dialog.py:99`; settings stay out of the snapshot).

**Revised (Q4, S2 finding 10): the P4 row scored H1 and H2 unevenly.** H2's cell read K
"provided the channel fold asks the guards" and H1's read "E only if built", but both need the
same new work: a channel fold plus the link guards (who may widen the set, which close is
final). `boardlog.restore` folds tasks and concerns only, so P4 is not inherited by H2; the
fair reading is **E, by a new fold, for both** H1 (with a facts table) and H2. Q1's own cells
were left as written.

**Two windows.** H1: SQLite serialises but does not judge; the later `UPDATE` of a state
table wins unmarked. H2: `os.link` keeps both, a channel fold marks contested, an unadopted
window refuses its first record (safe and loud). H3: last rename wins unmarked. H4: copies
diverge; with no writer identity in a record, wall-clock tiebreak is the only one and P11
says wall time can step. H5: derive-time `STALE`. H6: the existing same-session case. No
candidate pushes a change into another process's store. Revised by Q4-G (run, two
processes, 500 attempts each): an expected-version append ("append only if the last record
is the one I saw") is open to H1 (`BEGIN IMMEDIATE`, compare `max(seq)`) and H2 (`os.link`
to seen+1, `FileExistsError` = stale) on equal terms, so H1 gets no edge on "contested".

**Restore trigger.** A fact with no owning session has no trigger in `_launch` (restoring
there is per-session, gated on `spec.resume`). Two unbuilt places: (a) at startup beside
`_recall_fleet`; (b) at the first member's resume. (b) leaves a channel with no resumed
member out of the store, so the card line has nothing to draw from. Q1 could not establish
whether a launch can overtake `_recall_fleet` (Q5 answered it, below).

**Functional core.** H1 can be persistence only if wired as boardlog is: derive pure
(`boardfacts.outcomes`), write in an observer half on its own thread, read on a worker and
enter as a value intent (`BoardRestored` pattern). It breaks if a reducer arm queries the
database or a SQL constraint's refusal decides whether a link change happened: temptation,
not capability.

**Sizes (judgement, read).** H1 L, H2 M, H3 S (link only), H4 M, H5 M-L, H6 S on top of
shared work. Revised after Q4: H2's "P1-P10 and tests come free" holds for append/read/codec
but not the fold; with `facts(kind, body)` and `body = boardlog.encode(record)`,
**H1 = H2 + an SQLite layer**, about M+ vs M. **Not established:** SQLite under
concurrency/crash (Q2/Q3 own it); `_recall_fleet` ordering; whether the link has history;
whether an older build is run against a newer config dir. No candidate was built.

#### Q2: what this interpreter's `sqlite3` does (run, `q2_probe.py`)

**Method.** `q2_probe.py` is stdlib only, runs under a fresh `$TMPDIR` directory it removes,
and the same file re-runs as `--worker` processes so each writer is its own OS process and
connection. Sections: versions; two writer processes (each transaction reads a counter,
inserts a row, writes `read + 1` computed in Python, so a non-isolated transaction loses an
update silently); SIGKILL during a 20-row write (the SQLite writer sleeps 1 ms per row so
kills land inside the open transaction; 200 kills per variant, kill 5-120 ms after ready,
seed 20261017; the file variant re-implements boardlog's tmp+fsync+`os.link` and does not
import it); `isolation_level` quirks via `set_trace_callback`; schema growth against an
older reader; inspectability; `mypy --python-version 3.11 --strict` on the probe. `--q4`
adds Q4-B..J (about 255 s). Two full runs (172 s, 176 s); figures are the second; the first
agreed on every zero and 500 but differed on rollback counts (deferred 8 errors not 28;
`busy_timeout=0` split 494/506 not 0/500).

**Environment (run).** Work dir, `~/.config/pptmstr` and the tree are one ext4 device.
SQLite 3.40.1, `THREADSAFE=1`, `threadsafety` 3. Defaults: `journal_mode=delete`,
`synchronous=2` (FULL, also WAL), `busy_timeout` 5000 ms (Python's `connect(timeout=5.0)`;
SQLite's own default is no handler). The Python floor is >=3.11; a Mac install may run
3.11-3.14 with an unmeasured bundled SQLite. SIGKILL is a process crash, not power loss.

**Two writer processes, 500 transactions each (run).**
- WAL, `BEGIN IMMEDIATE`, timeout 5000: 1000 acked, 0 lost, 0 locked; longest BEGIN wait
  3334 ms.
- Rollback, `BEGIN IMMEDIATE`: 999 acked, 1 `database is locked` after 5006 ms; longest
  wait 1831 ms.
- WAL, `BEGIN DEFERRED`: 500 acked, 500 locked each in <0.5 ms (upgrade fails at once,
  timeout never consulted). Rollback deferred: 972 acked, 28 locked.
- WAL, Python default (no BEGIN): 1000 acked, **500 lost updates, no error**.
- `busy_timeout=0`: 500 acked, 500 errors in both modes (a 500/0 split is the loser burning
  attempts).
- No acknowledged write was lost anywhere. p50 commit about 5-7 ms WAL, about 12 ms
  rollback (FULL).
- Revised (Q4-E, 100 ms think time): 1000/1000 in both modes, no error, longest wait 45 ms;
  the 3.3 s tail and 5 s failure are back-to-back-load artefacts. Q4-D (one process, two
  threads, own connections): 0 lost in both modes, still a 3.4 s WAL tail and one 5 s
  rollback failure, so the tail is not cross-process; a writer thread plus a whole-table
  reader: 0 partial groups in 13468 reads (WAL), 205 (rollback, reader starved). More than
  two writers: not run.

**SIGKILL (run, 200 each).**
- WAL, one `BEGIN IMMEDIATE` per group: 141 kills in group, 59 in COMMIT; 0
  `integrity_check` failures, 0/200 partial groups, 0 acked groups lost (a kill in COMMIT
  left the group whole 48x, absent 11x).
- Rollback: 113 in group, 87 in COMMIT; 0/0/0; a non-empty `-journal` after every kill.
- WAL with autocommit per INSERT (wrong setup): **200/200 partial groups**.
- Files (boardlog mechanism): 200/200 partial groups, 0 torn files, 170 `.record-*.tmp`
  left behind (matches `append`'s docstring). boardlog's atomic unit is the record; the
  writer finished 6.7 records per run so "acked lost 0" is vacuous. It matters only if a
  fact were split across records.
- Q4-C (checkpoints under kills): `wal_autocheckpoint=1` (84 in COMMIT, 116 in group) and
  explicit `wal_checkpoint(FULL)` per group (41 inside the checkpoint): 0 failures, 0
  partial, 0 lost. 0 in 200 bounds the per-kill rate below about 1.5% at 95%, a bound not a
  proof.

**Transaction control on 3.11 (run).** A SELECT sends no BEGIN; INSERT gets an implicit
deferred BEGIN; `CREATE TABLE` none. After two INSERTs and an exception: default mode with
`with conn:` 0 rows (atomic); `isolation_level=None` with `with conn:` 2 rows (**not**
atomic, `with` never begins); `isolation_level=None` with explicit
`BEGIN IMMEDIATE`...`ROLLBACK` 0 rows; default mode with `executescript` 2 rows
(`executescript` commits the pending INSERT). Atomic and isolated needs
`isolation_level=None` plus explicit `BEGIN IMMEDIATE` in your own context manager. 3.11
lacks `autocommit`/`LEGACY_TRANSACTION_CONTROL`; `mypy --strict` rejects
`connect(..., autocommit=False)` at 3.11, and types `isolation_level` as a `Literal`
excluding `""` (omit the argument for legacy mode). The "every way silent" claim is
revised: the DEFERRED+WAL failure is loud; the silent ones are default control, `with conn:`
under `isolation_level=None`, and `executescript`.

**Schema growth (run).** v1 `links(id,a,b)`, v2 adds `revoked_at` and a `decisions` table,
`user_version=2`. A v1 explicit-column SELECT keeps working and **reports the revoked link
as live**; `SELECT *` into a 3-tuple raises `ValueError`; the new table is invisible and
`user_version` is the only signal, if checked; positional INSERT fails, named-column INSERT
stores `revoked_at=NULL`. A new column matches boardlog's "ignores the key"; a new table
does not match `Unrecognised`. H1 would need a version check on open or one
`facts(kind, body)` table whose unknown kinds the reader counts (boardlog's format in
SQLite).

**Inspectability (run).** No `sqlite3` CLI; `python -m sqlite3` is absent on 3.11 (added in
3.12, fetched); `Connection.iterdump()` is the stdlib dump. A copy of a WAL `.db` alone: no
table with 100 uncheckpointed rows (`wal_autocheckpoint=0`); `backup()` had 100. Q4-F
(default autocheckpoint, 100 commits): copy alone 0 rows with the writer open, 0 after
SIGKILL (`-wal` left), 100 after clean close. The trap is a copy taken while pptmstr runs
or after a crash without the `-wal`.

**Not run.** Other Pythons or SQLite versions; macOS/APFS, network filesystems, tmpfs;
power loss or kernel crash; the real `boardlog.append` (re-implemented); the rate of the 5 s
rollback failure (seen once per full run, two occurrences).

#### Q3: what SQLite and Python document (fetched 2026-10-17, plus one run)

Quotes marked load-bearing passed through WebFetch's summarising model and should be
re-opened before being relied on. Nothing is recalled. Third-party WebSearch summaries were
not opened.
- **Atomic commit** (atomiccommit.html): atomic across OS crash or power failure, resting on
  `fsync` completing, atomic file deletion and reads returning what was written; no
  redundancy to detect corruption; broken NFS/Windows locking and lying `fsync` reported; a
  deleted hot journal is undetectable.
- **howtocorrupt.html:** `close()` of any descriptor on the file in the process cancels
  POSIX locks for all threads; 3.51.0 (2025-11-04) added defences, "not a cure-all";
  consumer drives lie about sync (in WAL a failed sync corrupts only during a checkpoint; a
  commit sync failure loses durability only); default `synchronous=FULL` advised; backups
  must copy `-wal`/`-journal` or use the backup API, `VACUUM INTO` or `sqlite3_rsync`.
- **WAL-reset bug** (wal.html section 11, howtocorrupt section 8.1): two or more
  connections, threads or processes, writing or checkpointing at the same instant can
  corrupt; present in 3.7.0 through 3.51.2, fixed 3.51.3 (2026-03-13), backports 3.44.6 and
  3.50.7. This machine's 3.40.1 is inside the range; the linked system `libsqlite3.so.0` is
  Debian `3.40.1-2+deb12u2`, changelog newest entry 2025-08-26, bug found 2026-03-03, so no
  backport (run). The trigger needs two connections that each write or checkpoint; one
  writing connection per database has no second connection to reset the WAL; two windows
  have two writers. Whether a read-only connection ever checkpoints (other than last close)
  is not stated. wal.html section 11.2 (fetched) says "the occurrence rate of this problem in
  the wild appears to be less than or equal to the expected occurrence rate of SSD
  malfunctions and/or cosmic-ray hits", and a later "UPDATE: 2026-08-24" on the same page says
  a reproducer now exists that does not use the special testing code hack. python.org 3.13/3.14 macOS installers bundle SQLite 3.50.4
  (`build-installer.py`, fetched): inside the range, below the 3.50.7 backport; Homebrew
  and uv builds unchecked. Tailscale "19 corruptions in six months" and the 3.52.0
  withdrawal are unverified search summaries.
- **WAL:** same host only (shared memory), not network filesystems; readers and writer do
  not block each other; `-wal` and `-shm` files; checkpoint starvation under always-present
  readers; `journal_mode=WAL` persists; multi-database transactions not atomic as a set;
  obscure `SQLITE_BUSY` on reads.
- **Locking/busy:** default transaction is DEFERRED and a read-to-write upgrade can fail
  `SQLITE_BUSY`; a busy handler may be skipped to avoid deadlock (load-bearing); the default
  busy callback is NULL; serializable, one writer, WAL snapshot isolation; no isolation
  within a connection.
- **PRAGMAs:** WAL with `synchronous=NORMAL` stays consistent but can lose the last commit
  on power loss; rollback needs `EXTRA` for last-commit durability; `fullfsync` (macOS
  `F_FULLFSYNC`) is off by default; `user_version` is the application's schema number.
- **Format/LTS:** newer SQLite reads older files back to 3.0.0; older reads newer only
  without newer features (WAL needs 3.7.0); support promised to 2050. `ALTER TABLE ADD
  COLUMN` cannot add PK/UNIQUE and `NOT NULL` needs a non-NULL default; other changes use
  the 12-step rebuild. Without `AUTOINCREMENT` rowids can be reused and fall out of order;
  with it they increase but are not sequential and rolled-back values can be reused.
- **Testing:** about 590x test code to library code, 100% branch coverage under proprietary
  TH3, crash testing in simulation; the WAL-reset bug lived under that regime.
- **Python:** 3.11 has no `autocommit`; 3.12 adds it (default `LEGACY_TRANSACTION_CONTROL`,
  announced to change to `False`; 3.15 keyword-only parameters); the context manager
  neither begins a transaction nor closes; `executescript` commits first;
  `check_same_thread` defaults on. Under 3.12 `autocommit=False` a transaction is always
  open, so floor-style `BEGIN` would error.
- **macOS fsync** (SQLite forum 2022-02-23, agwa.name 2025-08-29): plain `fsync` does not
  reach stable storage; enable `fullfsync`; WAL+FULL is sufficient on durability per
  agwa.name. No Apple docs fetched.
- **No sqlite.org event-log pattern found.** Leads only: trigger-enforced append-only
  tables, SQLite as a rebuildable projection, `sqlite-history`.
- **Q3 probe (run):** in rollback mode a raw `os.open/read/close` of the `.db` in the
  lock-holding process let a second process take `BEGIN IMMEDIATE`. In WAL it was refused
  (reason not established; see Q4-B for the correction).
- boardlog promise against documented SQLite: record whole (transactions, relies on fsync);
  no lost record (single writer, caller must retry); cross-process (POSIX locks plus the WAL
  bug); ordering (rowids need `AUTOINCREMENT`); prefix on cut (WAL+NORMAL may roll back);
  damage isolation (SQLite documents none); format growth (ADD COLUMN limits,
  `user_version`); network disk (local only); inspection (`grep` is not useful; copies need
  `-wal`).

#### Q4: the skeptic (S2) answered, and the comparison (run, `q2_probe.py --q4`)

**S2 findings, with verdicts.**
- **1 (SQLite's benefits have nothing to act on here):** partly; accepted for the narrow
  scope. No query on the frame path (the frame loop does no IO); one fact is one record;
  one writer thread under P13.
- **2 (H6):** accepted. Costs stand: an unresumed asker removes its decisions from every
  peer's view, which is fail-safe. `commandfile` is the precedent (one directory per
  command, create-once files).
- **3 (contested not solved by SQLite locking):** accepted; Q4-G, two processes, 500
  attempts, 0 and 1 ms between attempts. Files: 719 and 600 records (281 and 400 stale).
  SQLite: 997 and 979 records (3 and 21 stale). An earlier full run at 0 ms: 782 and 999.
  Every run: 0 duplicates, 0 gaps.
- **4 (WAL-reset trigger narrower; no backport here):** accepted, with the read-only
  checkpoint gap (Q3).
- **5 (`close()` lock drop; where it lives in WAL):** accepted and worse. Q4-B, 6 reps,
  identical (holder in `BEGIN IMMEDIATE` with a row pending, raw open/read/close in its own
  process, second process then tries). WAL: closing `.db` or `-wal` changes nothing; closing
  **`-shm`** lets the second process commit and the holder's `COMMIT` fails `locking
  protocol`, row lost (loud, `integrity_check` ok). **Rollback: closing the `.db` lets the
  second process commit; the holder's `COMMIT` reports `disk I/O error`, the holder's row is
  present and the second process's acknowledged row is gone, `integrity_check` ok: a
  silently lost acknowledged write** (mechanism not instrumented). So rollback is the more
  dangerous fallback from the WAL-reset bug. In practice: a review rule that no code in the
  process opens-and-closes the database's files; the plan's `publish()` (hash or copy of
  agent-supplied paths) is a concrete trigger and under H1 would have to refuse the three
  files.
- **6 (macOS):** accepted (3.50.4 above).
- **7 (autocommit default flip):** accepted on sources, runtime unrun. The proposed fix
  `connect(..., autocommit=LEGACY_TRANSACTION_CONTROL)` behind `sys.version_info` **fails
  `mypy --strict` at 3.12 and 3.14** (typeshed types the parameter `bool`).
  `connect(path, autocommit=True)` and setting `conn.autocommit =
  LEGACY_TRANSACTION_CONTROL` after connect pass at 3.11/3.12/3.14 and run on 3.11 (3.12+
  runtime not run; the operator refused the command `cmd-20261018T032801Z-025ebc50a02b`,
  no reason).
- **8 (unpriced costs):** (a) overstated: not every store is temp+`os.link`
  (`settings.save`, `brief.write_entry`, `sessions.py`, `layout_ini.py` use `os.replace`),
  but nothing in `pptmstr/` or `tests/` uses SQLite (grep); (b) backup trap accepted
  (Q4-F); (c) tests: `conftest`'s config-dir redirect does not reach a module-level path;
  (d) inspection accepted; (e) two SQLite copies refuted: no `.so` in the main venv contains
  `sqlite3_open`, `_sqlite3` links the system library.
- **9 (placement)** accepted (Q4-J). **9c** accepted: `facts(kind, body)` with
  `boardlog.encode` leaves H1 buying only transactions and indexes. **10** (Q1 scored P4 and
  size unevenly) accepted. **11** (Q2 gaps) accepted (Q4-C, E). **12** (threads) accepted
  with a correction (Q4-D). **13** accepted (no file argues for replacing boardlog). **14**
  accepted (`python -m sqlite3` is 3.12).

**H4 walked (read; the operator's "duplicated, reconciliation an extreme edge case").**
Copies diverge: crash between two members' appends (rare, about one 10 ms append window);
shutdown with a queue (rare; `CLOSE_TIMEOUT` 5 s); a member's recording stopped this run
(uncommon, lasts the process); a member unrecorded after any stray/unrecognised/contested
record (ordinary after an older build ran); a member not running at link or unlink
(ordinary unless the UI forbids closed cards; P12 makes this structural); two windows (rare;
a link exists only in one window's store); unlink racing link (does not occur in one
process). Verdict: partly; divergence is not an extreme edge case. Reconciliation can be
one rule with no clock: link records with ids minted by the store (Q4's wording; Q5 F7
corrected it to shell-minted uuids, below), unlink tombstones per id, live iff some restored
log has the link and none has the tombstone; widening is monotone, a charter edit or
re-adding a member is not. Three conditions as Q4 wrote them: ids minted by the store,
charter immutable per id (edit = unlink + new link), delivery checks liveness at handover (a
missing tombstone resurrects the link in that store). Q5 then grew them to about eight (see
Q5). On Q1's flagged cost: a
link arm that unions copies and keeps links out of `unplaced` leaves `Restore.short` and
`adoptable` untouched; the strict predicate need not be loosened. H4 with H6 needs no new
root.

**Comparison highlights.** H1 P4 needs a new fold; P9 changes (205 reads in 20 s against a
rollback writer); P14 lost; 800 kills of a transactional writer gave 0 corruptions and 0
partial groups (Q2 3, C): "the cost is in what surrounds it". H4/H6 pay P6's older-build
cost (every member's log short, as messages already do). H3 loses history.

**Judgement as Q4 gave it (superseded for the link record by Q5).** Narrow scope: channel
decisions H6; link record H4 > H2 > H3 (Q5 reversed this to H2 > H4 > H3). SQLite not
needed: contested detection symmetric (G), atomicity unused while one fact is one record,
concurrency unused in one window, queries nothing on any path may run. What it would add:
a second technology, review rules (`-shm`, module-level path, `autocommit` branch), a
version-dependent corruption bug in every build checked, a copy trap, loss of P14.
**Reversal triggers for the narrow case:** the charter must be editable in place with
history, or delivery cannot check liveness; unlink while a member is not running and a
resurrected channel line judged unacceptable; a channel fact that must span several
records atomically, or a consumer of a query that cannot be a fold over `Snapshot`;
whole-read of links measurably slow; the cross-process channel un-deferred. **Wider scope**
("interesting datastores"): H1 wins only with a named SQL use, data that has no other home,
a cost list shared across several uses, and a floor on the linked SQLite version or
acceptance of its WAL-reset rate; where data derives from boardlog the evidence points to
**H7**. The operator never confirmed the wider scope. **Plan question C** (a decision on
a lead with several channels: readable on every channel the asker is on, or only the one it
was raised on; and who is woken) does not change the judgement or storage: readability
derives from `Snapshot`, so either answer is a rule change in `decisions_readable_by`. One
format consequence holds only if C chooses "only the channel it was raised on": the decision
record must then carry its channel from its first version (an older build reads it as an
ordinary decision, narrower and so fail-safe; the field is cheap to add early and safe to add
late). Who is woken is the wake path's concern and is the same under every candidate. **Unsettled at Q4:** 3.12+
runtime; the rollback lost-write mechanism; Homebrew/uv SQLite; power loss; more than two
writers.

#### Q5: where the link record lives: a channel log (H2), not a copy per member's log (H4), not SQLite

**Question.** Settle H4 vs H2 vs H3 for the link record only, against a second skeptic (S3,
findings F1-F10, runs A-E). Messages stay in the sender's log whatever is decided. Dated
2026-10-18, `e57b027`. The operator's lean towards H4 and S3's argument were not used as
evidence.

**Method.** `q5_probe.py` (run with `PYTHONPATH=<worktree>` and the main venv's Python 3.11)
uses this tree's real `BoardWriter`, `boardsync.find`, `Store`, `app._open_board_log` and
`app._record_board`, with logs on disk under `$TMPDIR`, and asserts each claim.
- **A:** writes one orphan record for each family the fold matches on (`Claimed` for an
  undeclared task, `Edited` and `Delivered` for a never-posted concern), restores through
  `find` to `BoardRestored` into a fresh `Store`, tries a later append from a non-adopting
  writer and a second restore.
- **B:** mirrors `_launch` (`AgentSpawned`, then the real `_open_board_log`) against a drawer
  thread that drains and calls `apply_all` under the real `_record_board` in a tight loop;
  counts resumes where the two land in different batches and snapshots showing the root
  with no restore report.
- **C:** emits an operator intent (`DecisionDismissed`) from a second thread,
  barrier-synchronised onto the resume, with `boardfacts.outcomes` wrapped to add one fact
  for the resuming member as an H4 link record would (the only stand-in); also a forced
  order (announce, act, restore).
- **E:** times a synchronous `boardlog.read` + `restore_log` of 1, 10 and 100 channel logs
  of 10 or 200 `Posted` records, 7 repetitions, warm cache.

**Figures (run, 500 trials per run unless stated; every run ended `ALL ASSERTIONS HELD`).**
- **A:** all three orphans give `stray=1`, `Board.short=True`, `log_short=True`,
  `adoptable=False`; a later append by a non-adopting writer is refused (`kept=False`,
  P12); a fresh restore is unadoptable again. **One orphan makes a member unadoptable in
  every later process.** The same log restored twice leaves `restores` and `tasks`
  unchanged (the `report == prior` path), so a tombstone-only restore would be lost unless
  links are in the comparison (F10).
- **B:** announce and restore in separate batches in 114-150 of 500 resumes (22.8-30%; six
  runs: 150 and 128 run in Q5, 114 relayed from the task specification with its log not read,
  and 115, 122 and 124 from the three Q5-ranges runs; a seventh may fall outside), each time
  with a snapshot holding the root and no `restores[sid]`; every resumed session still ended adopted. The harness drains in a tight
  loop, so the rate is the harness's; what matters is that the split is reachable (no lock
  spans the two emits).
- **C:** forced order: the member ends `recording=False` ("its board changed before its log
  had been applied"). Raced (eight runs, 500 each): fact written 386-421; **unrecorded 77-111
  (15.4-22.2%)**; **skipped, then adopted without the fact 2-4 (0.4-0.8%)**, both reached
  in every run. Only runs 1-2 and the three Q5-ranges-C runs were read here; the three
  Q5-ranges runs' unrecorded and skipped counts are relayed from that task's result (log not
  read), and their written counts (421, 394, 397) are derived as 500 minus the other two. The skip happens when the act is applied before `_open_board_log` writes a
  `board_logs` entry: the member is adopted and its log silently lacks the link record,
  which nothing ever reports. Rates are the harness's, given a forced overlap.
- **E (ms; min-max seen over five probe runs):** 1x10 about 1.75-2; 10x10 6.3-10; 100x10
  61-94; 1x200 12-18; 10x200 118-191; 100x200 710-1020. Each of the three Q5-ranges values is
  a median of 7 repetitions; the two earlier cells are not recorded as medians of 7, and the
  record does not say whether a cell spans the two probe runs' medians or the 7 repetitions
  within them. A faster run (relayed, no values on record) was 15-25% below every cell. A link log is under 10 records and pairs-only means a
  handful of channels, so a synchronous read at the migrate slot costs **single-digit ms,
  warm cache**. One slow repetition per seven at 10x10 reached about 20 ms. **Cold cache
  and a slow or hung mount were not measured** (`_migrate_board_logs` already logs a line
  before a hung mount). Q5-ranges runs were launched with no `PYTHONPATH` and so imported
  the main checkout's byte-identical `pptmstr`; Q5-ranges-C pinned this tree.
- **Handover today (read + run):** a cross-session concern wakes nobody
  (`store._concern_wake` is worker-to-own-lead only). Delivery is the recipient's own
  `InboxRead`, queued through the same FIFO after `BoardRestored` (`_open_board_log` emits it
  with no `await` after `pool.submit`), so **a pull handover always sees the recipient's
  restored board, tombstones included**. A wake carries no content ("a worker sent you a
  concern. read_inbox() returns it."), sent at least `WAKE_WINDOW_S` (2 s) after.

**Why the link record is not in members' session logs (H4), by finding.**
- **F1 (accepted):** an unlink or member change for an unknown link id is an orphan and
  makes the log stray (A). H4's fold must treat orphan unlinks as normal and an identical
  repeat as held, not contested. Not stray: a member's own channel message naming the link
  (introduced by its own `Posted`).
- **F2 (partly refuted):** B shows the announce/restore split is reachable, but a pull
  handover is FIFO-after the restore and a content-free push leaks nothing. Rule: decide
  handover on the recipient's own read intent; push only a pointer. A reducer arm
  delivering on `AgentSpawned` would be unsafe.
- **F3 (accepted, inferred):** a tombstone must never be withheld. `_restored`'s
  `if differing:` reverts every placement; `_open_board_log`'s `_Unreadable` arm emits no
  `BoardRestored`; `boardlog.read` stops at damage. H4 needs tombstones applied even from a
  refused restore and "unreadable means not live", a liveness check that depends on restore
  state.
- **F4 (accepted, inferred; D not run):** a closed card plus one window yields two live
  links with different ids for one pair, since ids are independent and the union keeps
  both. Under H2 the one log shows the first link before any relink.
- **F5 (accepted):** H2's startup restore at the migrate slot (`_start` steps 1-3,
  `_migrate_board_logs` "synchronous, once, before the window opens") is first in the FIFO
  ahead of every recall card and launch, so no ordering against `_recall_fleet` exists, and
  E prices it in milliseconds. H4 is worse for closed cards: `_recall_fleet` reads no log,
  so a closed pair's link is invisible until a member resumes.
- **F6 (accepted, inferred):** a charter edit as unlink plus new link strands messages held
  on the old id, and Decided 4's NEEDS YOU backstop does not cover them. H4 needs
  `supersedes(X)` or both members recording; H2 orders an in-place `charter-changed` in one
  log.
- **F7:** link ids are shell-minted uuids, not store-minted (`bus.py` uses
  `uuid.uuid4().hex[:12]`); the reducer refuses a held or tombstoned id. The same under H2.
- **F8:** the rule is a UI precondition (the reducer cannot see `board_logs`): link only
  with both members running and recording, unlink whenever the link is visible. Even so
  (C), an unlink fact can reach an awaiting member, so the observer must defer link facts
  for an awaiting member, not unrecord it.
- **F9:** the `entry.awaiting` branch is reachable (C). **F10:** neither `NOT_THIS_SESSIONS`
  nor `OTHER_SESSION_HAS_ID` can fire on a new link kind (both arise only in the task and
  concern loops).
- **Structural (run, A):** P12 refuses an append to a log this process has not adopted, so
  H4 **cannot record a link to a closed card at all**. This is why the closed-card rule is
  needed under H4 and not H2.
- **Backfill on co-residence** (S3's repair): sound and uses the existing writer, but it
  does not heal a member never co-resident with the holder (a GONE peer) or the C silent
  skip, and removes none of F1, F3, F4, F6, which concern what a store believes before the
  logs meet.

**Why not a config file (H3):** a file holding current state loses the named acts unlink
and widen (P1, P4, P5, P7 lost; last rename wins unmarked across windows).

**Why not under `boards/` or `sessions/`:** Q1 finding 1 and Q4-J above (migrate carries a
channel off as a session; files warn at every start; a `channels/` directory is listed as a
session). Hence a third root.

**Why not SQLite (Q2-Q4):** one fact is one record, one window has one writer, and no path
may run queries, so H1's transactions, locking and indexes have nothing to act on here. It
adds a second technology, silent traps (default transaction control, `-shm` and rollback
`close()` loss, copy trap), a WAL-reset range with no fixed build on this machine or
python.org macOS, no `sqlite3` CLI (P14 lost), and an older reader that misses new tables
silently. Recorded as Decided 9's SQLite seam (the `facts(kind, body)` form).

**Judgement.** **H2(a), a channel log read and adopted synchronously at the migrate slot;
H4 second; H3 third** (reversing Q4's H4 > H2). Reasons: (1) Q4's deciding cost against H2
is gone (no ordering question, ms cost); (2) H4's three conditions grew to about eight and
sit in the strictest code (`Restore.adoptable` inputs, `_restored`'s refusal branch,
`_record_board`'s awaiting branch), while H2's are additive (a fold, a root, a writer keyed
by channel, a startup read); (3) delivery is one lookup in a log loaded before any session
runs; (4) a link to a closed card is recordable and drawable from the first frame under H2.
H4 still wins on no new root and the record travelling with its session's directory; size
roughly equal (M each, unmeasured). The closed-card rule is required under H4 and optional
UX under H2.

**What would reverse it:** a cold-cache or hundreds-of-channels startup measured slow (then
H2(b), load at first member's resume, brings back an ordering question); the link must
travel with a session's directory; the operator forbids unlinking a closed card and accepts
an irremovable link to a GONE peer (H4 re-walk); two windows on one channel become ordinary
(H2 reads contested every restore); the cross-process channel is un-deferred; a prototype
showing the reducer can refuse a relink while the peer's log is unrestored.

**Not run:** D (no H4 or H2 prototype; F3, F4, F6 stay inferred); E cold cache (needs root)
or a slow mount; B and C against the real frame loop and pool (the harness calls
`_open_board_log` with a stand-in state and mirrors `announce`); C's link fact is injected
by wrapping `outcomes`; no wake on a peer message existed to test the push side of F2.

#### Cannot be re-derived from the tree (sqlite-inspection)

- The probes are gone. Without `1513a23`, none of the figures above can be re-run: the
  SQLite runs (Q2, Q4-B..J), the Q1 and Q3 scratch probes (never committed), the Q5 B/C/E
  sample ranges, and the Q5-ranges and Q5-ranges-C logs (session-only `$TMPDIR`; some
  counts were relayed, not read).
- The tree-state facts (line citations, `_recall_fleet`/`_open_board_log` behaviour, no
  SQLite in `pptmstr/`) were read at `e57b027`; the modules have since been renamed
  (boardlog to journal, B1-B3 of the 2026-11 records), so the P1-P14 cites and the
  `BoardWriter` line numbers are historical.
- Every fetched quote is one summarising model's output from 2026-10-17; SQLite 3.51.x,
  3.52.0 and the WAL-reset advisories postdate Q3 and may have changed. The skeptic reports
  S2 and S3, the planning-lead relays, the operator's refused command, and the Q4 and Q5
  task chat are not reproduced.

### Evidence from the peer-message-shape research (M1-M3)

Source: `planning/2026-10-18-peer-message-shape/` (`m1-consumers.md`, `m1_sites.py`,
`m2-judgement.md`, `m3_checks.py`), kept in git history at `1513a23`. Decided 8 states the
result and the acceptance criteria. This section keeps the measurements behind it. The task
was to choose between K, H, H+, P1 and P2 by counting what each design makes a developer
remember. Everything was measured at `e57b027`, with Python 3.11.2 and mypy 2.4.0 under the
project's `strict = true` settings. **run** means the author executed it. **read** means the
author established it by reading code. Nothing was re-derived when this summary was written.

Terms (as in Decided 8):
- **K:** a peer message is a `Concern` with `channel`/`needs_answer`/`re`. Peers use
  `post_concern`/`read_inbox`, and `to` may name a channel.
- **H:** K's store type and widened `concern-posted` record, but separate `send_to_peer` and
  `read_peer_messages` tools.
- **H+:** H, but the log files a channel message under a new kind, `peer-posted`. This is a
  separate axis from the store type. M2 found it only after S4's finding 6.
- **P1 / P2:** a `PeerMessage` type with its own kind and tools. P1 puts
  `Concern | PeerMessage` in one `Snapshot.concerns`. P2 gives peers a map of their own.
- **S4, S5:** the two skeptic passes. S4 made 13 findings (M2's header); the bundle does not
  say how many S5 made, and cites S5 findings 1, 2, 5 and 8 and items N1 and N2. **M3:** the
  run that settled S5.

#### M1: consumer census (run for sites, read for classes)

**Method.** `m1_sites.py` is stdlib and AST-based, run as
`python -B -I m1_sites.py <root> [--tests] [--m2]`.
- A site is the innermost function, method or class body holding a match, or the
  module-level statement if none. Each `case` arm of a `match` is its own site. Docstrings
  and comments never match.
- A match is a name, attribute or definition in a fixed list of types, intents, effects,
  boardlog record classes and projections, or any name containing `concern`. A boardlog
  record name counts only if imported from `boardlog` or qualified with it. `concern` /
  `incident` fields, parameters and keywords match. String constants match on `post_concern`,
  `read_inbox` and the boardlog kinds.
- "inbox" was dropped as a definition word because it matched the operator's NEEDS YOU pane
  (`ui/inbox.py`). `--m2` adds four prose strings, the names `lead_briefing` and
  `_concern_audience_lines`, and record names used bare inside `boardlog.py`. Without `--m2`
  the output is byte-identical to the first run (`diff`).
- **Counts:** `pptmstr/` 137 sites (27 import-only statements excluded), `tests/` 367 (62
  excluded). With `--m2`: 143 and 546 for `pptmstr/` + `tests/`. The six new production
  sites are `boardlog` `Known` (`:454`), `boardlog._named` (2 arms), `driver._system_prompt`
  and `templates._concern_audience_lines` (2 arms). Two of the 36 new test sites pin prose a
  peer changes: `test_wake_asker.py:484` and `test_templates.py:718`.

**What it cannot see (read, covered by hand).**
- Callees that never spell a concern name: `driver.resolve_role`, `role_of`, `role_status`,
  `_stamp_bus_call`, `bus._sender`, `app._send_wakes`, and the `_REVIEW` string set. These
  became the 7 "found by reading" sites.
- Generic helpers shared with tasks and decisions (`_quoted`, `_said`, `_one_line`,
  `basis_label`, `role_name`, `address_in_session`). They are the same for any message, so
  they are not counted.
- Indirect projections (`BoardTask.concerns`, `Digest.incidents`). The author followed both
  chains by hand through `bus._reasons_text`/`_task_lines`/`_incident_lines` and the board
  and digest panes.
- No `getattr` on concern fields exists. A tool-name string assembled from parts would be
  missed, and grep found none. Field enumerators exist in `boardlog._KINDS`/`_HINTS` (derived
  with `get_args(Known)`) and in `tests/test_boardlog.py:2342` (a `dataclasses.fields`
  walker).

**Classes (read).** **I:** identical for a peer. **D:** differs for a peer. D kinds are
authority/standing, wake, routing/addressing, obligation, threading, task_id, display,
gate/approval, restore/log and other. **F:** needs a new field only. **N:** a peer cannot
reach it. Each D site was also marked "remember: yes/no": does a derived `is_peer`
projection make it right without the site remembering to call it? The classification
assumed: peers use `post_concern`/`read_inbox` (K only); only leads send; a message is
filed in its sender's log; each side's rung governs; the charter is judged at the parked
declaration.

| M1 counts | I | D | F | N | total |
|---|---|---|---|---|---|
| `pptmstr/`, script | 113 | 8 | 10 | 6 | 137 |
| `pptmstr/`, found by reading | 4 | 3 | 0 | 0 | 7 |
| **`pptmstr/` total** | 117 | 11 | 10 | 6 | 144 |
| `tests/` | 334 | 2 | 15 | 16 | 367 |

- **The 11 D sites, by kind.** wake 3 (`store._concern_wake`, `effects.WakeReason`,
  `wake_line`'s CONCERN_TO_LEAD arm). routing 3 (`bus.post_concern`, `driver.resolve_role`,
  `role_status`). display 3 (`bus.read_inbox`, `driver.role_of`, `board.board_concerns`).
  task_id 1 (`board._open_concerns_by_task`). authority 1 (`templates.lead_briefing`).
  Obligation, threading, gate and restore differ at no existing site. They are new fields
  (the F rows) plus consumers that do not yet exist: the needs-answer count, Decided 4's age
  rule, and a DIGEST thread.
- **F (10):** `approval.summarize`, `BoardConcern`, `boardfacts._filed`, `boardlog.Posted`,
  `RestoredConcern`, the restore `Posted` arm, `model.Concern`, `store._restored_concern`,
  and `concern_label`/`concern_mark` in `ui/board_pane`.
- **N (6):** the operator's closing notice (`closing_notice`, `is_closing_notice`,
  `_operators_notice`, and the `TaskClosed` arms in `store` and `boardfacts`), and
  `worker_prompt`.
- **Test F (15):** `test_boardlog.py` (8, including the field walker at `:2342`),
  `test_boardfacts.py` (4), `test_bus.py` (2), `test_model.py:335`. Test N (16): closing-
  notice, worker-prompt, and prose-only decision tests. The test classification is coarser:
  only tests that sounded cross-session, wake-related or field-enumerating were read in full.
- **I rows are I because (read):** keys on `concern.sender[0]` already suit a peer filed in
  its sender's log. `role_name` already says "from another session". Every agent-facing body
  goes through `_quoted` behind `| `, every subject through `_said`, and a board read lists
  only notes that named a board task, so a peer's text never reaches the recipient's workers.
  Two arms have no production emitter: `ConcernEdited` and `ConcernWithdrawn`. `git log -S`
  (run) shows only `135f917` added an emitter, in `fake_driver.py`. `eccaa24` and `a6b3dea`
  added arms only.
- **M1's original headline:** 8 of the 11 D sites "must remember" under K, 3 do not. Of the
  8, `read_inbox` plus `role_of` were silent. Forgetting `_concern_wake` gives no wake (safe),
  and `post_concern`, `resolve_role` and `role_status` give a refusal (loud). `lead_briefing`
  is silent under every design (prose has no type).

**Revised after S4 (the corrections).**
- Finding 10: `WakeReason`/`wake_line` are the same edit under every design, not "K:
  remember no".
- Finding 2: the `post_concern` and `read_inbox` tool descriptions go false under K only,
  silently. `test_wake_asker.py:484` pins one. The D tests are 4, not 2, and the I tests are
  an upper bound of 334 (finding 12).
- Finding 3: `_concern_audience_lines`' STRICT arm says "Messages between agents are reviewed
  by the operator". That is D and silent under all designs. `test_templates.py:718` pins it.
- Finding 4: `to` shares one namespace between roles and channels. `resolve_role` and
  `_address_for` are K-only silent sites.
- Finding 5: every worker is offered the bus tools (`BUS_TOOL_NAMES`, and `tools=None`
  inherits all). "Only leads send" is enforced nowhere, so a `sender[1] is None` refusal is
  needed in whichever handler sends. Same under all designs.
- Finding 9: `task_id` on a peer message is "a rule choice, not a measurement". The fixed
  rule is "it names the sender's task" (no edit). S4's claim that `test_board.py:423`/`:827`
  flip is refuted, because both post same-session mail. Only a global rule would flip `:423`.
- Finding 12: S4's claim that `fleet_view._kept` is a silent omission is refuted (read).
  `fold` uses `_kept` only for sub-agent cards, and a peer message is root to root.
- Finding 1 (run): see M2 (a). **K-only silent sites: 7, not M1's 2** (M1's revision note
  counts them as `read_inbox`, `role_of`, the two tool descriptions, `resolve_role` and
  `_address_for`, plus the older-build misread of finding 6).

**M1 (a)-(e): factual claims.**
- **M1 (a), quoting (read).** Bodies are quoted behind `| ` on every agent path. Subjects
  are quoted in double quotes (`_said`), not behind `| `. `_operators_notice` uses the
  `_ANSWER` mark, which is correct for operator text. `post_concern`'s reply echoes `to`
  back only to the writer.
- **M1 (b), wake (read).** `_concern_wake` returns `()` for `sender[1] is None or
  recipient[1] is not None or sender[0] != recipient[0]` (anything but a worker of the same
  session addressing its root), then `()` again for `is_operator(sender)`. A peer falls
  through to no wake, and
  `test_wake_asker.py:148`'s `other-lead` case pins that. A peer branch is about 13 lines (a
  sketch, not run): 1 call-site line passing `snap`, about 7 in `_concern_wake`, 1
  `WakeReason` member, 3-4 for the `wake_line` arm that `assert_never` forces. It is the same
  under K and P, and excludes the undecided loop rule.
- **M1 (c), is `sender[0] != recipient[0]` a peer test (read).** Reliable for the operator as
  sender (claims never cross sessions), and for store notices (only four `Concern(` sites:
  `post_concern`, `closing_notice`, `_restored_concern`, the fake driver). It is wrong without
  `sender[1] is None and recipient[1] is None` for a sub-agent of another session, which
  fails toward stricter standing. It is silently wrong if a `concern-posted` record lacks
  `recipient_id`: `boardlog._party` falls back to the address string and `node_of` maps
  `"lead"` to the sender's own lead. That needs a hand-edited or foreign-written log. S4
  finding 7 (read): this does not weigh for P, because a P restore arm calls the same
  `node_of` and the one-line guard ("a peer record with no `recipient_id` is `NotPlaced`") is
  the same under every design.
- **M1 (d), unknown key vs unknown kind (run, a scratch probe using the real
  `boardlog.decode`/`restore` and the on-disk `append`/`read`/`restore_log` path).**
  - A `concern-posted` carrying `channel`/`needs_answer`/`re` decodes as plain `Posted` with
    the fields dropped without a word, and the board restores not short, holding an ordinary
    concern A-lead to B-lead.
  - A new kind decodes as `Unrecognised` and the board restores **short**.
  - Finding 6 (run): `settings.config_dir()` and `sessionfile.root()`, imported from five
    checkouts (this one, main, `ui-rework`, `feat-packaging`, `feat-hybrid-permissions`), all
    give `~/.config/pptmstr` and `.../sessions`, with `XDG_CONFIG_HOME` unset. Every build on
    the machine reads every session, and `boardsync`'s docstring already names the case. So
    the older-build read is routine, and every build today is older than any peer feature.
  - Downstream (run): a widened record plus its `concerns-delivered` restores as an ordinary
    delivered concern with nothing reported, so the old build's `read_inbox` writes the
    `Delivered` that starts Decided 6's obligation for a reader that never saw
    `needs_answer`. A new kind restores short with `stray=['Delivered']`, and the old build
    cannot deliver what it never placed.
- **M1 (e), K gets free, P re-plumbs (read).**
  - K gets free: the approval card (`ui/inbox.DESCRIBED`, with new args shown anyway), the
    queue row (`approval.summarize`'s `_BUS_POST` arm), gate parking (`_REVIEW`, and
    `_AUTONOMOUS_AUTO = _REVIEW`), edit-in-flight (`EDITED_KEY` stamped on every bus call),
    incident and basis marks, and incidents in the sender's digest. For log and restore K
    needs only three fields.
  - P needs a `DESCRIBED` entry, a `summarize` arm, a name in `_REVIEW` and `bus.BUS_TOOLS`
    (else it reaches its handler unstamped), a digest slot or union, a second board
    projection or none, and a record kind with its `Known`, `_named`, `restore`, `outcomes`
    and generator, plus `_restored`'s placement loop.
  - A peer *thread* in DIGEST is new under both. A non-running peer lead is never
    `of_earlier_run`, so it reads "waiting" under both.
- **Not measured in M1:** the size of P in sites, whether a model uses either shape well, and
  any built code (the 13-line sketch was not run). Forks were not examined: whether a fork's
  new session id makes `sender[0] != recipient[0]` true between parent and fork.

#### M2: judgement

**M2 (a), S4 findings settled.**
- Accepted: 2, 4, 5, 6, 7, 8, 10, 11, 12, 13.
- Partly accepted: 1, 3, 9.
- Refuted: the `fleet_view._kept` omission (within 12), and the second half of 9.
- Finding 13 (claims (a)-(c) hold) was not re-run.
- **Finding 1 (run).** S4 claimed P's `assert_never` covers none of K's 8 sites. A minimal
  `PeerMessage` sharing `Concern`'s field names under `mypy --strict`:

  | Case | mypy |
  |---|---|
  | A: attribute access, return type widened to the union | nothing |
  | B: same body, return left as `tuple[Concern, ...]` | error: incompatible item type |
  | C: union element passed to a function typed `Concern` | arg-type error |
  | D: a field only `Concern` has (`task_id`) read over the union | union-attr error |
  | E: `match` missing the `PeerMessage` arm, then `assert_never` | error |
  | F: a separate `peers` map that a consumer never reads | nothing |
  | G: `isinstance(c, Concern)` with the peer branch falling through | nothing |

  - **On the real tree (run).** In a scratch copy of `pptmstr/` with `Snapshot.concerns`
    widened to `Concern | PeerMessage`, mypy reports 9 errors in 3 files (with `task_id` on
    `PeerMessage`) or 13 in 4 (without). They fall at `model.inbox_of`, `store._apply`
    `InboxRead`, `store` `BoardRestored`, `store._restored` (x2), `boardfacts._filed` (x2),
    `boardfacts._changed` (x2), and `board_concerns`/`_open_concerns_by_task` (x4, without
    `task_id`). Widening every flagged annotation took two rounds and 8 edits. The widening
    then exposed one more error, in `read_inbox`'s call to `_operators_notice`.
  - **Where mypy does not point (P1):** `_concern_wake`, `post_concern`, `resolve_role`,
    `role_status`, `role_of`, and `read_inbox`'s "another agent". That is 6 of K's 8 D sites.
  - **Two traps in P1, both at lines mypy points at (the quickest fix is silently wrong):**
    the widened `_filed` builds a `boardlog.Posted` from the peer and type-checks, which files
    a peer as an ordinary `concern-posted` and reproduces the field-vs-kind hazard in the new
    build; and the widened `inbox_of` hands peers to `read_inbox`. The reviewer then has to
    choose the right fix.
  - **Where S4 is wrong:** P1 does point at the store/log path, because `inbox_of`, the
    restore, `_filed`, `_changed` and `InboxDelivered` are all annotated `Concern`. It does
    not point at addressing, display or wake.
  - **mypy ignores `PYTHONPATH`.** A first probe without `MYPYPATH` gave nonsense errors, so
    every mypy result sets `MYPYPATH` to the tree checked. An unmodified copy checks clean
    ("no issues found in 85 source files").

**M2 (b), corrected counts.** Of 152 production sites (143 from `--m2`, 7 read, plus
`_address_for` and `BUS_TOOL_NAMES`), only the ones that differ between designs are listed.
The rest are I under K, H and H+, and N under P (a peer never reaches them, and their parallel
is new code). Classes follow M1's rubric. A D site carries how it fails when forgotten:
**silent** (wrong output, nothing existing fails), **safe** (the feature visibly does not
happen), **loud** (refusal or error), **forced** (mypy points at it).

| Site | K | H | H+ | P2 (separate map) |
|---|---|---|---|---|
| `bus.read_inbox` rendering | D silent | I (once `inbox_of` excludes peers) | I | N |
| `driver.role_of` | D silent (same path) | N | N | N |
| `post_concern` and `read_inbox` @tool descriptions | D silent | I | I | I |
| `driver.resolve_role` namespace, `driver._address_for` (finding 4) | D silent | N | N | N |
| older build reads the log (not a site) | silent | silent | loud (short) | loud (short) |
| `model.inbox_of` | I (peers wanted here) | D silent: must exclude channel mail, or `read_inbox` delivers it as "another agent" and marks it read | D silent (same) | N |
| `boardfacts._filed` | F | F | D silent: must pick `peer-posted` by `channel`; forgotten, a restart turns the peer into a concern | N |
| `store._restored` placement loop | I | I | I | D silent: peers in `Board` are never placed, so they vanish on resume |
| `digest.digest` incidents | I | I | I | D silent (minor): a marked peer is missing from the sender's digest |
| `app._newest` | I | I | I | D silent (cosmetic): "written up to" ignores peers |
| `ui/widgets._GATE_PROBES` | I | D silent (cosmetic) | same | same |
| `bus.post_concern` routing, `resolve_role`, `role_status` | D loud | N | N | N |
| `store._concern_wake` | D safe | D safe | D safe | new arm, forced |
| `board.board_concerns` | D safe | D safe | D safe | N (P keeps peers off boards) |
| `approval._REVIEW`, `bus.BUS_TOOLS` | I | D loud (an unlisted tool parks on every rung; an unstamped one raises) | same | same |
| `ui/inbox.DESCRIBED`, `approval.summarize` | I / F | D visible-degraded (generic card, body not editable as prose) | same | same |
| `boardlog` `Known`, `_named`, `restore` arms | I / F | I / F | forced (new kind) | forced |
| `_apply`, `boardfacts.outcomes`, `fleetsync.changes` arms | I | forced if a new read intent | same | forced (new intents) |
| `WakeReason`, `wake_line`; `lead_briefing`; `_concern_audience_lines`; only-leads refusal | same under all: forced; silent; silent; silent | | | |

Silent, unforced, design-specific hazards (hazards equal under all designs cancel):

| | K | H | H+ | P1 | P2 |
|---|---|---|---|---|---|
| count | 7 | 2 | 2 | 3 (+2 pointed at, where the quickest fix is silently wrong) | 3 (1 data loss on resume, 2 minor) |
| sites | `read_inbox`, `role_of`, 2 descriptions, `resolve_role`/`_address_for`, old build | `inbox_of`, old build | `inbox_of`, `_filed` | P2's three (P1 restores through the same placement loop) | placement loop, digest, `_newest` |

The H+ and P2 cells of this count are recounted in "Revised (S5; M3)" at the end of
`m2-judgement.md`, and M2's cells above are left as it wrote them. Notes on the table:
- H's `inbox_of` must exclude channel mail, else `read_inbox` delivers and marks it read via
  the wrong tool. H+'s `_filed` must choose `peer-posted` by `channel`, else a restart turns
  the peer into a concern. P2's placement loop never places peers, so they vanish on resume.
  The P2 digest and `_newest` omissions are minor and cosmetic.
- P1 carries P2's omissions and adds the two traps under finding 1 (M2 (a)).
- `_GATE_PROBES` is excluded from the count because it is equal across H, H+, P1 and P2.
- Loud or safe sites are not counted, and neither are forced ones or ones that are the same
  under all designs.
- The older-build misread: silent for K and H, loud (short) for H+ and P. It cannot be
  repaired later, because it lives in builds that already exist.
- M1's "K 8 must-remember vs P 0" is withdrawn on both sides: K's design-specific silent
  count is 7 and P's is 3, not 0. H does not remove the `read_inbox`/`role_of` pair for free,
  since the hazard moves to `inbox_of`.

**M2 (c), the threshold, written before it was applied.** The disclosure: it was written
after the runs and before tallying a verdict, and H+ was named after reading the log-kind
evidence. Each rule is derived from STYLE.md.
1. The measure is silent, unforced, design-specific hazards. Loud, safe and forced sites do
   not count, and neither do same-under-all hazards. STYLE section 1, "Derive; do not store":
   "whoever remembers is where this codebase's defects have historically come from". STYLE's
   "Sum types, not base classes" earns credit only where the type check actually fires.
2. A silent misread by another build that routinely reads the same log counts as one hazard
   that cannot be repaired later (the boardlog "format only grows" contract; Decided 5).
3. A design wins outright only by a gap of >= 2, because 1 is within the noise (S4 moved M1's
   count by 5, M2 moved S4's by 1). Within a gap of 1, ties break: (i) against any design
   with rule 2's unrepairable hazard; (ii) toward fewer new parallel structures, each needing
   a STYLE section 3 pin test; (iii) toward fewer sites touched.

**M2 (d), the judgement.**
- **K is out.** 7 against at most 3 is a gap of >= 4. Its hazards are prose and addressing
  that no type can carry, and separate tools remove them.
- H, H+, P1 and P2 are within a gap of 1 and tie. Tie-break (i) removes H, which carries the
  unrepairable misread. Tie-break (ii) picks H+ over P1 and P2. H+ has two parallels: two
  read projections over one map, and two posted kinds. P adds a type, two intents with arms
  in three reducers, a restore placement path, a `Board` field, a digest slot, and twins for
  every envelope test.
- It narrows and partly reverses Decided 8: it keeps the tools and the "new kind, so an older
  build notices" argument, and drops "its own record type" in the store. The type buys mypy
  coverage only on the store/log path, and the hazards were in addressing, display and wake.
- **What would reverse it.**
  - To P: a recount finding net >= 3 more H+-only silent sites than P-only ones. The original
    ">= 2 more" was an arithmetic error (see "Revised (S5; M3)").
  - To H: an operator ruling that an older build misreading a newer log does not matter, for
    example a separate `XDG_CONFIG_HOME` per worktree.
  - To K: a ruling that peers must arrive through the one `read_inbox`. K would have to be
    re-measured with a structural `channel:` prefix in `to`, which nobody has costed.

**M2 (e), what each costs, and moving between designs.**
- **Cost.** Estimated by reading only:

  | Design | Existing sites touched | New parallels needing a pin |
  |---|---|---|
  | K | about 17 | 0 |
  | H | about 25 | 1 (the inbox partition) |
  | H+ | about 31 | 2 (partition; posted kinds) |
  | P2 | about 45 | >= 3, plus twins of envelope tests (unmeasured) |

  - K's ~17 (the source's own approximation; its list names more items than that): the 10 F
    sites, `post_concern`, `resolve_role`, `role_status`, `read_inbox`, `role_of`, the
    `_address_for` guard, two descriptions plus `test_wake_asker.py:484`/`:148`, and the
    same-under-all four.
  - H's 25: K's F sites, `inbox_of`, `peer_inbox_of`, two handlers, `_REVIEW`, `BUS_TOOLS`,
    `DESCRIBED`, `summarize`, `_GATE_PROBES`, and a read intent's three forced arms.
  - H+ adds the record class, `Known`, `_named`, `restore` arms, the `_filed` branch and the
    `test_boardlog.py` generator.
  - P2's 45: a type, two intents with arms in `_apply`/`outcomes`/`fleetsync`, record kinds,
    a `Board` field and its restored type, the `_restored` placement and its `_timeless`
    twin, a digest slot, `_newest`, and the five approval/tool surfaces.
- **Moves.**
  - K to H: tools only, no format change.
  - H to H+: add the kind. Messages already written widened stay misread by older builds
    forever.
  - **H+ to P: a store refactor only, with no format change** (the log already files peers
    under their own kind, and `peer-posted` restores into `PeerMessage`). This is why H+ is
    the no-regret start.
  - K/H to P: a permanent second restore path for widened `concern-posted` with a channel.
  - P to H+/K: a restore that folds `peer-posted` into `Concern`. It is cheap, and the kind
    stays in the format.

**M2 (f), `needs_answer`/`re` on team concerns.** On the record, yes (defaults `False`/`None`,
which claim nothing). On `post_concern`, not now. Widening the tool every worker sees would
turn Decided 4's age rule on for in-team mail, which has its own wake and `raise_decision`.
That would be STYLE section 3's "a channel that duplicates a path". Peer-ness stays derived
from `channel is not None`. The sentence "a cross-session concern with no channel is refused
at restore" was retracted by S5 finding 5 (read). It is not finding 7's guard, it contradicts
`_restored_concern`'s docstring (a recipient in another session is placed "like any other"),
and it would turn red
`test_boardfacts.py::test_a_log_restored_into_another_process_is_the_board_the_first_one_held`
(`_AGENTS` spans sessions, and it asserts `unplaced == ()`). Neither guard exists in the tree,
and neither makes `_restored_concern` dropping `channel` loud.

**M2, not run.** No design was built and no pptmstr test was run. P1's "quickest fix" is one
plausible edit sequence. The P2 omission list came from `grep` plus reading. The "older
build" was this worktree's `boardlog`, never an actual older branch.

#### M3: S5's needs-a-run items, run with `m3_checks.py`

**Setup.** `python -B m3_checks.py WORKTREE` (3.11.2, mypy 2.4.0) builds 13 scratch variants
under `$TMPDIR/m3/trees/<variant>`. Each is a copy of `pptmstr/`, `tests/` and
`pyproject.toml` with literal text patches that must each match exactly once, so a moved tree
stops the script. Probes run in child interpreters with `PYTHONPATH` at the variant and print
`pptmstr.__file__` first. mypy runs with `cwd` and `MYPYPATH` at the variant. Bytecode is off.
- **Shortcuts that limit the runs.** `peer-posted` is a scratch `PeerPosted(Posted)` subclass
  chosen in `_filed` by `channel is not None`, so it inherits every `case Posted()` arm. P2 is
  a scratch `peers` tuple on `Board` and a `peers` map on `Snapshot` that nothing reads, which
  is exactly the hazard under test. The "older build" is the unmodified worktree.
- **A: `inbox_of` and `store._restored_concern` (run).**
  - Without the partition, mypy is clean and a live channel concern is in `inbox_of(B)`.
  - With `channel` on `Concern` and `RestoredConcern` and `inbox_of` partitioned but
    `_restored_concern` unchanged, mypy is clean. Live, the concern is not in `inbox_of(B)`.
    Restored, `channel` is `None` and it IS in `inbox_of(B)`, with `unplaced == ()` and
    `short == False`. S5's N1 is confirmed silent. With the copy added, the restored
    `channel` is `'x'` and it is not in `inbox_of(B)`.
  - With `channel` keyword-only with no default, mypy gives **4 `call-arg` errors**:
    `model.py:2473` (`closing_notice`), `store.py:2994` (`_restored_concern`),
    `fake_driver.py:1033` and `bus.py:3002`.
- **C: what `_filed` writes, and what each pin catches (run).**

  | Variant | kinds written | round-trip pin | kind pin | older build reads it |
  |---|---|---|---|---|
  | widened `Posted` | `concern-posted` | PASS | **FAIL** | `Posted`, not short, placed, in `inbox_of(B)` |
  | `peer-posted`, store copies | `peer-posted` | PASS | PASS | `Unrecognised`, short, not placed |
  | `peer-posted`, store does not copy | `peer-posted` | **FAIL** | PASS | same as above |

  Each pin catches what the other misses, so H+ needs both. `_filed` is confirmed silent and
  rule-2 class: the widened mistake type-checks, passes the round trip, and every older build
  misreads it.
- **D: `Concern(`/`RestoredConcern(` constructions in `pptmstr/` (run, by AST).** Only
  `store._restored_concern` (`store.py:2994`) must copy `channel`. `bus.py:3002` (the team
  `post_concern` handler), `model.py:2472` (`closing_notice`) and `fake_driver.py:1033` pass
  nothing, which is right. `boardlog.py:1257` (`RestoredConcern(` in the `Posted` arm) matters
  only under the widened-`Posted` mistake. `dataclasses.replace` sites keep the field on their
  own. This confirms M1 claim (c)'s set.
- **E: does the field walker reach `store`? (run).** No. `test_boardlog.py` imports
  `pptmstr.store` only inside one test (`:1875`), and the walker passes (2 passed) with
  `store._restored_concern` patched to raise, so reading imports alone would not have settled
  it. The walker fails as soon as `Concern` gains `channel` ("a board fact with nowhere to
  go", `{'channel'}`), but either fix satisfies it, so it pins neither the kind nor the store.
  The store-reaching round trip
  `test_a_log_restored_into_another_process_is_the_board_the_first_one_held` fails when
  `_restored_concern` raises. With `peer-posted`, no copy and the generator `_concern`
  unchanged, it shows **40 passed**. Once the generator sets `channel` it fails, and with the
  copy added it shows 40 passed again. The generator builds `Concern` by keyword, so a new
  field takes its default unless someone remembers it.
- **P2's three sites (run, mypy clean).** The placement loop restores a board with one peer
  to `concerns == 0` with `unplaced == ()` and `short == False`. `app._newest` returns `None`
  (vs `7.0` when the record is in `concerns`). Digest incidents are 0 for the peer in `peers`
  (vs 1 in `concerns`). All three are confirmed silent.
- **B, `bus._withheld` (S5 N2): not run.** It exists only if `send_to_peer` accepts
  `incident`, which was undecided when M3 ran. It was counted only in "peer incident" rows,
  on S5's reading (read). Decided 8 later ruled `incident` out, so `_withheld`'s "reads it
  with read_inbox" is unreachable for peers.

**M2 Revised (S5; M3), the recount.**

| Case | H+ | P2 | Gap | Result by rule 3 |
|---|---|---|---|---|
| peer `incident`, digest site counted | 4 | 3 | 1 | tie |
| peer `incident`, digest struck as by-design (S5 finding 8) | 4 | 2 | 2 | P2 outright |
| no peer `incident` (`_withheld` unreachable, digest moot) | 3 | 2 | 1 | tie |
| any of the above with `channel` keyword-only, no default | 3/3/2 | 3/2/2 | 0/1/0 | tie in every case |

- H+'s sites are `inbox_of`, `_filed`, `_restored_concern` and the conditional `_withheld`.
  P2's are the placement loop, `_newest` and the digest incidents.
- The threshold arithmetic was corrected, not the threshold. From M2's H+ 2 and P 3, P wins
  outright only when H+ - P >= 2, which is net +3 (H+ 5 vs P 3). Net +2 is a tie.
- Open in the rubric: whether a pin test in a design's own spec takes a site off the count.
  M2 counted `inbox_of` as silent while proposing a partition pin that would catch it, so M2
  read rule 1 as "only mypy uncounts". If a pin uncounts a site, H+'s `inbox_of`, `_filed` and
  `_restored_concern` drop, and P2's could be pinned the same way. That needs re-measuring
  both columns.
- **Tie-break (i), two readings.** Under the literal reading (any design that carries the
  misread when one site is forgotten) H+ with only the round-trip pin carries it at `_filed`,
  and so does P1 at the widened `_filed`. P2's peer writer is a new arm forced by its new
  intent, so on S5's reading it carries it at no forgotten existing site: P2 wins. If the kind
  pin is a stated acceptance criterion of H+ and a pinned site does not count as "carried",
  H+ survives and (ii) picks H+. Under the narrow reading (only a design that always carries
  it is out), H+, P1 and P2 all survive and (ii) picks H+. M3 did not choose a reading; the
  operator chose H+ and Decided 8 writes the kind pin into the acceptance criteria.

**H+: the pin for `_filed`.** The pin asserts on the **encoded** kind, which is what an older
build dispatches on (`decode`'s `_KINDS.get(kind)`). It asserts neither on the class nor on
`isinstance(record, boardlog.Posted)`, which a correct `PeerPosted(Posted)` subclass would
fail.
- **The frozen set.** The set equals `boardlog._KINDS` at `e57b027` (run, compared). It is 14
  kinds: `task-declared`, `task-claimed`, `task-released`, `task-reclaimed`,
  `task-version-handed`, `task-completed`, `task-closed`, `task-amended`,
  `task-writes-accrued`, `concern-posted`, `concern-edited`, `concern-withdrawn`,
  `concerns-delivered`, `recording-stopped`. It is meant to be a literal, never derived from
  `boardlog._KINDS`, because a derived set would let the pin pass once `peer-posted` had
  joined it.
- **The check.** Build a `Concern(..., channel="x")`, `apply` a `ConcernPosted`, JSON-decode
  the encoded kind of the first fact, assert it equals `"peer-posted"` and is not in the
  frozen set. `m3_checks.py`'s `kind_pin` implements it and fails under widened `Posted` and
  passes under `peer-posted` (run, C). The pytest form was not itself run, since it needs
  `Concern.channel` and `import json`.
- **What the pin removes.** It removes `_filed`'s exposure for every change after it lands.
  It cannot protect the change that lands it, so it has to be in that change's acceptance. No
  peer record exists yet, so nothing written before the pin is exposed. `_filed` is H+'s only
  rule-2 site, and S5 read it as the one place the kind is chosen (read, not run).
- **A required `channel` (keyword-only, no default).** It takes N1 off the count (4 errors,
  run) but does not touch rule 2: an old build never runs `_restored_concern` on a peer,
  since it decodes `peer-posted` as `Unrecognised` (run, C).
- **N1's damage while the copy is missing (read, not run).** B's `read_inbox` delivers the
  peer and `outcomes` writes its `Delivered`. After the fix, that message restores with its
  channel but delivered, so `read_peer_messages` never shows it. Later messages are
  unaffected.
- **Together** the pin, the end-to-end round trip and a required `channel` leave H+ with no
  silent rule-2 site and no silent restore site. What remains is `inbox_of` (pinned by the
  partition test, still counted under M2's rubric) and the conditional `_withheld`.

**Not run in M3.** B. No real H+ or P2 was built. No older-branch build was run. The full
pytest suite was not run on any variant (only the two named tests), and mypy was not re-run
on the copies-`channel`, `store`-raises or generator-patched variants. P1's carrying the
misread at `_filed` is M2's run, relayed. P2 carrying it at no forgotten site, and `_filed`
being the only place the kind is chosen, are S5's readings, relayed. The digest-strike and
peer-`incident` cases were presented, not decided.

#### Cannot be re-derived from the tree (peer-message-shape)

- **Every site count and the per-site table** (137/143/144/152 production, 367/546 including
  tests; the I/D/F/N classes with `file:line` refs and qualified names) were taken at
  `e57b027`. The tree has since built H+ (`Concern` now carries `channel`, `link`, `re`,
  `quiet`; `PeerSent` and `peer-posted` exist), so the lines moved and the scripts' literal
  patches would stop on a moved tree. The class assignments (D/F/N, "remember",
  silent/safe/loud) were read by hand and exist nowhere but the table in git at `1513a23`. The
  test-site classification by name is coarser still.
- **The S4 and S5 skeptic reports** were not in this bundle. Their findings survive only
  through M2's table and the "Revised" notes.
- **Probe scripts and outputs under `$TMPDIR`** (the M1 (d) probe, the M2 union and H+ probes,
  the scratch mypy tree and the 13 M3 variants) were never committed. Only `m1_sites.py` and
  `m3_checks.py` were, and they were not re-run for this summary.
- **mypy results** (the 9/13-error widening, the 4 `call-arg` errors) are for scratch copies
  at `e57b027`. Their line numbers (`model.py:2473`, `store.py:2994`, `bus.py:3002`,
  `fake_driver.py:1033`, `boardlog.py:1257`) no longer match.
- **The `git log -S` history** for `ConcernEdited`/`ConcernWithdrawn` (`eccaa24`, `135f917`,
  `a6b3dea`) is re-derivable from git. The `config_dir()` check from five checkouts depended
  on checkouts present on that machine.
- **H+ was built** in `a6b0f51` and `720b406` (per `planning-status.csv`), so M2 (e)'s
  31-site cost for H+ can now be compared with the real diff. Nobody has done so. P's 45 sites
  and the twins of envelope tests remain estimates, not measurements.
