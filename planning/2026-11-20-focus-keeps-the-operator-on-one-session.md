# FOCUS keeps the operator on one session (2026-11-20)

Item C3 of `2026-11-20-the-coordinator-retrospective-against-the-tree.md` (U5). Amends
`2026-10-15-ui-rework.md`, "DETAIL acts in FOCUS only (2026-10-16)", and narrows a rule
of `archive/2026-08-10-layout-proposals.md` to TRIAGE. The archive record is not edited.

## The two recorded rules that collided

**Land on what took its place.** `archive/2026-08-10-layout-proposals.md`, "What was
built", item 4 (the retrospective cites it as "finding 4"; the diagnosis section's
finding 4 is about space allocation and is not this rule):

> the remembered index is consulted only to decide where to land *after* the key stops
> matching, which is what lets a run of approvals be worked without the cursor jumping
> back to the top.

Built as `FocusState.settle`: when the obligation under the cursor leaves, the cursor
lands on whatever now holds its position in `needs_you` -- any session's row.

**Never yank a session the operator chose.** `ui/focus.py`, `OnNode`:

> **Pinned** -- the operator clicked a card with no obligations. A deliberate "show me
> this session", which is also the gesture that opens FOCUS. It holds even when work
> arrives, because yanking someone off the session they just asked for is the same
> failure as auto-switching the layout under them.

The pin covered only a card that owed nothing when clicked. A card that owed something
put the cursor on an obligation, and when that was answered the first rule ran -- in
every layout, since `settle` runs every frame (`app.begin_frame`) -- and FOCUS
switched to another session's row with nothing on screen announcing it. FOCUS docks
no NEEDS YOU, so the row it landed on was not even visible as a row.

## The operator's ruling, verbatim

> My thought is that, in FOCUS, I perform the function of the Detail but I don't get
> moved from session to session.

## What was built

`FocusState.settle(snap, *, keep_session=False)`. The frame loop passes
`keep_session=True` when the current layout is FOCUS (`app.begin_frame`). With it:

- **An obligation that leaves** is followed by the same session's row nearest where it
  was -- the first of that session's rows at or below the position, else the last
  above -- so one session's run is still worked in queue order. With none, the cursor
  stays on the session (`OnNode` of the node it was on).
- **A cursor resting on a session** (unpinned `OnNode`) takes that session's own new
  work, a sub-agent's siblings included, and never another session's. TRIAGE still
  hands it to the queue's oldest.
- **Unchanged in FOCUS:** a command that leaves is still marked where it was
  (`OnDeparted`, same session); a pinned node and a link still hold; a cursor naming
  nothing (startup, or its session removed) still takes the queue's oldest, because no
  session is being held then; `j`/`k`, a card click and a digest or inbox click are
  operator acts and still move anywhere.

TRIAGE is exactly as before: `keep_session` defaults to False, which every other caller
of `settle` gets.

Choices made, and why:

- **The layout's name, not `review.queue_on_screen`.** That signal says whether NEEDS
  YOU was drawn, which decides where to *act*. This rule is about which layout the
  operator chose: keyed on the queue being drawn, opening NEEDS YOU in FOCUS would
  start moving the operator between sessions, and closing it in TRIAGE would change
  TRIAGE -- both break the property this work must hold.
- **The hold is not a pin.** The `OnNode` FOCUS leaves on an emptied session is
  unpinned, so switching to TRIAGE hands the cursor back to the queue as a resolve
  there would have. Pinning it would carry FOCUS's rule into TRIAGE.
- **A default argument**, despite `Scope`'s argument against defaults: `settle` has
  callers in about fifteen test files, and the default is the behaviour every one of
  them was written against. The one production caller passes it explicitly.

Verified: `tests/test_focus.py` (FOCUS and TRIAGE readings side by side, including a
resolve in FOCUS with another session's row next in NEEDS YOU). Not verified by a test:
the `app.begin_frame` wiring that reads the layout name; it was read, not run, against a
live runner.
