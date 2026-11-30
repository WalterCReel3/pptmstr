# A session can start already linked

**Dated:** 2026-11-20 · **Status:** design, not built; nothing boarded. Every R below is the team's
proposal, written in an unattended round, and none is the operator's decision until the operator
reads it. · **Found by:** inventory item B7 of
[`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md);
the retrospective's §8 U4 (`~/Documents/pptmstr-coordinator-retrospective-2026-11.md`). ·
**Evidence:** working tree of `feat-coordinator-and-bug-fixes` on 2026-11-20, while link-1, ui-2 and
others were mid-edit. Every code claim is **read** and cited by symbol; nothing was run. Where a
claim rests on another task not yet built (link-3, link-4, des-effort) it is **relayed** from that
task's specification. · **Builds on:**
[`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md) R1 and
[`2026-10-17-two-leads-in-one-window-share-a-channel.md`](2026-10-17-two-leads-in-one-window-share-a-channel.md)
proposal item 1.

## What was asked

The operator, in the retrospective's UI report (§8, tagged [op]):

> U4 | Linking sessions | Linking is only possible after a session exists. A new coordinator or
> lead had to be created first, then linked in a second step. | Session linking available in the
> New Task dialog, so a session starts with its channels. | Medium

The 2026-10-17 record's proposal item 1 already named it: "Select two session cards and choose
Session ▸ Link leads, or name an existing session in the launcher." That sentence is the lead's
proposal text from that record, not the operator's words; only the Session ▸ Link leads half was
built. The operator's words on relinking, from the link record's D2, also bear on it: "For an old
session I was to be able to just relink using the new system."

## What the tree does today (read)

- **The link form** (`ui/link_form.py`) asks for one peer, a channel name and a charter, checks
  `link_form.refusal` (which is `Snapshot.link_refusal`) on the frame it is submitted, then calls
  `app._link_pressed` → `app.link_leads`, which adds the shell's own two refusals (a charter over
  `channels.log.CHARTER_CHARS`; `AppState.channels_unlisted`) and emits `ChannelLinked`.
- **The store** refuses a `ChannelLinked` by `Snapshot.link_refusal`: bad name, not a pair, id
  held, name live, a member not a running root (`nodes[(member, None)]` absent or `is_final`), and,
  until link-3 lands, a member not recording. A refusal applied after the form closed is said by
  `app._record_channels` through `_not_done`: "#name: the leads were not linked: reason".
- **The launch path** (`app._launch` → `go()` → `start()`): `pool.submit(session)` calls
  `SessionPool._admit` → `AgentSession.announce`, which emits `AgentSpawned` and then calls
  `on_announced` synchronously; `_admit` then `_start`s the run with `asyncio.create_task`, so the
  run's first line does not execute until `start()` next yields. `start()` then opens the board
  log (`_open_board_log`) and emits `SessionSettled` — directly if `session.announced`, otherwise
  from `on_announced` (a resume held behind a run still ending under its id). Nothing is awaited
  between `pool.submit` and that emit (the comment says so, and the code holds it).
- **`Bridge.emit`** is a put on one unbounded FIFO queue, safe from any thread; the draw thread
  drains and applies in order.
- **New Task never knows the new session's id**: `LauncherState.spec` builds a `LaunchSpec`, and
  the `AgentSession` (and so the id) is made inside `start()`.
- **A lead is not told in-band that it was linked.** No wake or message follows `ChannelLinked`
  (grep of `store/waking.py`, `waketext.py`, `templates.py`). It learns from the peer tools, and
  link-4 adds a report of a lead's own links (relayed: link-4's spec, inventory E3).

**Consequence worth stating:** building this before link-3 would refuse every link. The shell's
`recording` set is read when `ChannelLinked` is built, and the new session's board log is opened
by `_open_board_log` only after `pool.submit` returns, so at announce the new member is never in
`AppState.board_logs` and the store answers `NOT_RECORDING`. R1 of the link record removes that
check; this design depends on it, as inventory B7 says.

## Requirements (team's proposal, not agreed)

- **R1 — New Task takes zero or more links, each a pair.** A "links" section below the team row,
  collapsed by default and headed with its count, holds rows of *peer, channel name, charter*,
  with "add a link" and a remove per row. Each row is one pair link (Decided 7 stands: pairs
  only); a coordinator that starts with four leads has four rows. The peer list is the link form's
  list, drawn by the same function, so after ui-2 and link-3 it shows short rows with the project
  and greys every session that cannot be linked, with the reason. Zero rows is today's launch,
  unchanged.
- **R2 — the peer is a running root in this window, the new session is not offered to itself.**
  Candidates are `session_menu.link_peers` as link-3 leaves it, read from the frame's snapshot.
  A session still being launched elsewhere is offered once it is announced, not before. For a
  resume picked in New Task, the picked session's own id is excluded.
- **R3 — everything checkable before launch holds the launch.** On press, each row is checked for
  what does not need the new session to exist: a peer chosen, the peer a running root, the name
  valid (`is_channel_name`) and not live (`Snapshot.live_channel`), the name not used by another
  row of the same dialog, the charter within `CHARTER_CHARS`, and channel logs listed
  (`channels_unlisted is None`). Any refusal is a launch hold, drawn as the dialog's other holds
  are (`LauncherState.launch_hold`, the `_HOLD_*` lines), naming the row; nothing starts and
  nothing typed is lost. This is the link form's rule — a refusal costs the operator nothing they
  typed — applied to the launch.
  - **How the check is shared, not copied.** `Snapshot.link_refusal` takes members that all
    exist. The check before launch has one member that does not. Proposed: split the name and
    per-member rules out of `link_refusal` into private pieces and add
    `Snapshot.link_refusal_before(name, peer)`, built from the same pieces, so the two cannot
    drift; a test pins that for every refusal other than the absent member they agree. The
    rejected alternative — calling `link_refusal` with a placeholder member and discarding its
    `NOT_RUNNING` — reads as a refusal that is then ignored, and would hide a real `NOT_RUNNING`
    of the peer behind the placeholder's.
- **R4 — the link is emitted when the session is announced, before its run can act.** The links
  ride on the launch to `start()`. They are emitted at the one point `SessionSettled` is emitted
  today — immediately if `session.announced`, else from `on_announced` — directly after it, one
  `ChannelLinked` per row, in row order. That point is after `AgentSpawned` is on the queue (so
  the root is in the store, state not final, when the link is applied) and before the run task
  executes its first line (so before any tool call the session makes reaches the store). The new
  session is therefore never observed unlinked by itself, and the store's own refusal is the
  only one left that can fire after launch.
  - **Why not link before the session exists.** The store refuses a member with no root
    (`NOT_RUNNING`), and the link record's R5 forbids ids with no card in the store. Admitting a
    pending member would be a second notion of "running" for the reducer to keep.
  - **Why not link from the draw thread after `_reap_launches` sees the session start.** That is
    a frame or more after the run began; the session's first turn could call the peer tools and
    find no link. Emitting from `start()` costs nothing: `link_leads`' minted values (a uuid, a
    wall time) and its static refusal (`channels_unlisted`, set once at startup) are safe to read
    from the asyncio thread, and `Bridge.emit` is safe from any thread.
  - **A launch that starts nothing links nothing.** A `LaunchRefused`, `LaunchHeldOnChanges` or a
    pool that is shut returns before `pool.submit` succeeds, so no `ChannelLinked` is built, and
    the draft goes back with its rows (R6).
- **R5 — a link refused after launch is said, and the session runs unlinked.** Between the press
  and the announce, the peer can end or another link can take the name. The store then refuses
  that row's `ChannelLinked` and `_record_channels` says it as it does for the link form. Proposed
  wording, naming both sessions because the operator pressed New Task and not Link leads:
  "#name: <new card's title> was started but not linked to <peer label>: <reason>". Rows are
  independent: one refused does not unlink or stop the others, since each link is its own act
  with its own log (Decided 9, revised). The session is **not** told by pptmstr; it learns its
  links from link-4's report, which is the same source a lead linked by Session ▸ Link leads has.
  The rejected alternative, all-or-nothing, needs a new intent that applies several links as one
  and a rollback of links whose logs were already queued, for a race the operator sees and can
  repair with Link leads in one step.
- **R6 — the rows are part of the draft, and do not outlive the launch.** `launcher.Draft` gains
  the rows, so a failed or held launch hands them back (`report_failure`, `_load`), and the Draft
  pin test covers them. `left_by_launch` clears them: the same rows pressed twice would be
  refused `NAME_LIVE` the second time.
- **R7 — links are not a property of the session.** The rows travel on `LaunchSpec` as
  `links: tuple[LinkAsked, ...] = ()` (a frozen peer/name/charter value), because `_launch` is the
  one path every start takes and the spec is what reaches `start()`. Three things keep that from
  making a link a premise of the session:
  - `LaunchSpec.from_record` does not carry links, so Fork and Retry start unlinked — the
    operator's scope: "Forks are unique and shouldn't inherit at this point."
  - `fleetsync.launched` does not write them; a session's file never names its links, so a
    resume recreates nothing. A resumed session keeps the links it has by id (link record, scope).
  - The resume form's spec (`launcher.resume_spec`) carries none.

  The default of `()` departs from `LaunchSpec`'s row-9 lesson (a droppable field silently changes
  a launch) on purpose: every constructor except New Task's *should* drop it. A test pins
  `from_record(...).links == ()` and that `fleetsync.launched`'s keys name no link.
- **R8 — a resume from New Task may add links too.** The mechanism is the same (R4 fires at the
  resumed session's announce, which for a session held behind a run still ending is when that run
  has gone), and it is the relink D2 asks for: an old session resumed and linked under the new
  system in one press. The picked session's live links are listed read-only above the rows, so
  the operator does not add one it already has.

## Beside effort and model (des-effort)

des-effort designs an effort control beside the model combo in the same dialog (relayed: its
spec). The two do not interact in meaning: effort is a property of the session, stored with it and
carried by a resume and a pick (`LauncherState.pick_session` fills model, team and cap today, and
by des-effort's spec would fill effort); links are acts on the window's channels and are never
filled from a record (R7). They share three files and one value:

- **`pptmstr/ui/launcher.py`** — effort sits on the model row; links get their own collapsed
  section below the team row, so the dialog does not grow when no link is wanted
  (`body_room`'s floor is unchanged).
  *As built (nl-tidy, 2026-11-22):* the collapsed section did grow the dialog, by about 52 px on
  screen, because a collapsed header still takes a row. With no link rows, links are now a
  "link…" button on the team row, and the section appears only once a row exists. A link made
  at launch is stamped (`ChannelLinked.at`) when its session is announced, not when launch is
  pressed, so a held resume's link never predates its session.
- **`LaunchSpec` (`pptmstr/model.py`) and `launcher.Draft`** — both gain a field. The Draft pin
  test must name both.
- **`pptmstr/app.py`** — effort reaches `AgentSession`; links reach the `SessionSettled` emit
  point. Different lines of `start()`.

Whichever lands second rebases on the first; the build plan orders them so that is this one.

## Open (each with what is done if nobody answers)

- **O1 — should a session told in its task that it is linked be told when a link is refused?**
  The operator's task text may say "you are linked to the API lead on #api". If that link is
  refused, the text is wrong and only the links report says so. Unanswered: nothing is injected
  (R5); the operator sees the refusal, and link-4's report is the session's truth. Telling the
  session would be pptmstr authoring an in-band message about an operator act it does not author
  for Link leads either.
- **O2 — the same peer on two rows.** `Snapshot.link_refusal` allows two links between one pair
  under different names, and Link leads allows it. Unanswered: allowed here too; this dialog does
  not invent a rule the form does not have.
- **O3 — the retrospective's two coordinators on the same leads** (§2.6, §3 row 12): starting a
  new coordinator linked to leads an old one still holds is now one press. Nothing here retires
  the old one; the link record leaves successors out ("let's leave out successors"), and so does
  this.

## Not doing

- A link to a session that is not running, or to one being launched in the same press (two new
  sessions linked to each other). Each needs a member with no root in the store.
- Telling the new session its links in its opening text (O1).
- Recording links in the session's file (R7).

## Build plan

One build task, after its dependencies; then review.

1. **nl-1 — New Task links the session it starts.** *Depends on* link-3 (R1 of the link record,
   the peer list with reasons, `link_refusal` without recording), ui-2 (the peer row), and the
   des-effort build task that edits `launcher.py`, `model.py` and `app.py`, whichever is boarded.
   *Writes* `pptmstr/ui/launcher.py`, `pptmstr/ui/link_form.py` (the peer list as a function both
   dialogs call), `pptmstr/model.py` (`LaunchSpec.links`, `LinkAsked`,
   `Snapshot.link_refusal_before` and the split), `pptmstr/app.py` (emit at the `SessionSettled`
   point; the refusal wording), `tests/test_launcher.py`, `tests/test_link_form.py`,
   `tests/test_link_wiring.py`. *Must not break:* "A launch with no link rows behaves exactly as
   before, and no session started from New Task makes a tool call before the links pressed for it
   are applied or refused." Tests: the before-launch check agrees with `link_refusal` for every
   refusal but the absent member; a held launch keeps its rows; `left_by_launch` clears them;
   `from_record` and `fleetsync.launched` carry no links; a launch whose peer ended between press
   and announce runs unlinked and says so naming both sessions; the `ChannelLinked` intents are
   on the bridge queue after `AgentSpawned` and before anything the run emits (a fake session whose
   run emits on its first line).
2. **rev-nl — review nl-1** against this record and its property. A reviewer reads; a verifier
   (F1, if built) re-runs the ordering test.
