# A coordinator session holds a mandate, not a superuser's reach

**Dated:** 2026-10-21 · **Revised:** 2026-11-20, in the section "2026-11-20: a run that used it
before it was built" at the end. Text above that section is the 2026-10-21 record, kept as written;
a bracketed *2026-11-20* note marks each part a later ruling supersedes or qualifies. ·
**Status:** concept, with four operator rulings of 2026-11-20 folded in. Those rulings are
decided, and are quoted in the revision. Nothing else here is decided, no mandate is on a board,
and no coordinator code exists (`pptmstr/` at `a28f951`, read). The revision's proposals and build
plan are a builder's, not agreed. · **Status as written 2026-10-21:** concept. Nothing here is
decided or on a board, and no research has been run for it. Everything below "The operator's
words" is the lead's analysis from 2026-10-20, read against the inter-lead channel's records and
not measured. "Coordinator" is a working name only (operator). · **Raised by:** the operator, as
feedback and then as a spitball, during round three of `feat/inter-team-linking`.

## The operator's words

> A higher level manager prompt that can interact with and direct the task team leads would be
> useful too

> basically my "I don't remember which tab was doing this thing, you figure it out"

> how would an OPTIONAL "coordinator session", whose sole purpose is more automation on top of
> session leads, fit the model pptmstr is building? Treat "coordinator" as a working name only

> Just spitballing here. With the right gating I could see a coordinator session being very
> powerful. A special card in the fleet with all other sessions paired to it. The power to spawn
> new tasks (with gating), expand and contract priviledges (with gating). But I'm also sensing
> pitfalls such as overreach, context muddling, and confusion when well defined session teams are
> needed as well where there is a feature coordinator.

## Two needs share the name

1. **Finding:** "which tab was doing this, you figure it out". This is a question over the whole
   fleet (titles, boards, digests, recent turns), and its answer is "session X, task Y".
2. **Directing:** sending leads work and following it up.

The two need different powers. Finding is much cheaper and safer, and may not need an agent at all.

## How it fits what exists

**Directing is the shape pairs-only was built to allow.** Decided 7 of
[the channel plan](2026-10-17-two-leads-in-one-window-share-a-channel.md) reaches N>2 "through a
lead that is a member of several pair channels, which is a coordinator by convention". A
coordinator is that lead. You link it to each lead it may direct, and it uses what rounds one to
three built:
- `send_to_peer`, gated by its own rung (Decided 1);
- channel decisions (Decided 3, 12);
- wakes and the K backstop (Decided 10);
- provenance on what a lead declares at its request.

**Authority stays with each lead's board.** The coordinator asks. Work enters a board only through
that board's lead declaring it, gated by that board's rung (proposal items 3 and 7, Decided 1). A
coordinator that could declare onto another lead's board would bypass both provenance and the
receiving rung.

**The topology research priced this shape** as O2-star
([R4 in the topology evidence](2026-10-17-two-leads-in-one-window-share-a-channel.md#evidence-from-the-channel-topology-research-r1-r5)):
- **Costs:** a hop per exchange, extra approvals on a reviewed coordinator, and a single point of
  failure.
- **Benefit:** no evidence in this setting. The "hubs contain errors" results come from hubs that
  check work, not hubs that forward it.
- **The 2026-10-17 run:** every third party sat above or below the leads, not among them as a peer.

**Finding doesn't fit yet.** "No agent can … see a session it isn't linked to: discovery is the
link" (proposal item 1). Answering "which tab" needs a fleet-wide read, which would be a new grant:
read-only, and given by the operator.

*[2026-11-20: qualified by `dq-9c155bbf34f9`. Discovery is the link stands; an agent learns the
link graph by surveying the leads it is linked to. A fleet-wide read for an agent is neither ruled
in nor out. See "The operator's rulings".]*

## The missing concept: a mandate

The powerful version, a card paired with every session that can spawn work and change privileges,
needs something pptmstr doesn't have: a **scoped, revocable mandate** the operator grants.

- **Scope:** which sessions or projects it covers.
- **Powers:** read, message, propose a spawn, propose a privilege change.
- **Ceilings:** for example "may propose sessions in project P, at most STRICT, at most 3".
- **Expiry:** optional.

Anything outside the mandate is refused, not just reviewed. That is what separates a delegate
from a superuser.

| Power | What it rides on | Gate |
|---|---|---|
| A card paired with every session | links, one pair per lead (Decided 7) | linking stays the operator's act; a mandate might link in bulk |
| Directing leads | `send_to_peer`, channel decisions, wakes | the coordinator's own rung |
| Spawning tasks or sessions | new: a proposal that parks | the operator approves |
| Expanding or contracting privileges | new: a proposal to change a session's rung | the operator approves, **always**, even on AUTONOMOUS |

**A coordinator can propose a privilege change but never apply one.** It never changes its own
rung or its own links, and never proposes past its ceiling. Without that rule, a coordinator on
AUTONOMOUS could escalate itself.

## Pitfalls, and the mechanism each needs

- **Overreach:** the mandate's scope and ceilings, enforced as refusals.
- **Context muddling:**
  - The coordinator reads summaries (cards, boards, digests, NEEDS YOU), not transcripts by
    default, and pulls rather than receiving every lead's mail.
  - Its context holds routing state, not the work.
  - If it starts carrying the work, it has become a lead, and the window should say so.
- **Confusion with feature coordinators:**
  - One concept at different scopes. A feature coordinator holds a mandate over the two or three
    leads it is linked to; a fleet coordinator holds one over everything.
  - Provenance names the mandate behind every directive.
  - Two mandates' directives colliding on one lead is a decision for the operator, never a silent
    override. *[2026-11-20: still unbuilt, and the run hit it with two instances of one
    coordinator, not two scopes. Handing links to a successor is out of scope by the operator's
    ruling; see "Against each pitfall".]*
- **Gate fatigue (not named by the operator):** if every coordinator act parks, the operator
  approves more than before. Ceilings are what could make bounded acts safe to auto-approve. How
  far to go is to be measured, not guessed.
- **Which instruction wins (not named by the operator):** the operator always wins. A lead should
  see the source of each instruction, and the coordinator should be told of the operator's direct
  instructions rather than discover them. *[2026-11-20: the mechanism is superseded by
  `dq-60150a946159`. pptmstr gets no ruling primitive and pushes nothing; the sessions carry a
  ruling across their links themselves, marked as relayed. "The operator always wins" stands.]*

## A sequence, if it is pursued

1. **Fleet search in the UI,** over the store that already exists: session titles, task titles and
   results, digests. It's deterministic, needs no agent, and may answer "which tab" well enough to
   make the agent version a fallback.
2. **A read-only coordinator:** a mandate granting read over a scope. It answers questions.
   *[2026-11-20: the run did this over links, by asking leads, with no mandate. Under
   `dq-9c155bbf34f9` that is the path for the link graph.]*
3. **A directing coordinator:** the mandate adds messaging over links the operator grants.
   *[2026-11-20: exercised in full over links, with no mandate.]*
4. **Proposals** for spawns and privilege changes, always parked, within ceilings.
5. **Bounded auto-approval within ceilings,** only after measuring how much gate fatigue step 4
   causes.

Each step stands alone. The test that it is a layer and not a dependency: the window behaves
identically with no coordinator present.

## Open questions only the operator can answer

*[2026-11-20: the run's evidence on each, and new questions, are in "Open questions, revised".]*

- Does "you figure it out" need transcripts, or are titles, boards and digests enough?
- Should the coordinator only tell the operator which session to go to, or also act on it (message
  that lead)?
- One coordinator per window, or per project?
- The name. "The session holding the fleet mandate" describes it. "Coordinator" stays the working
  name until one is picked.

## Not checked

- Whether fleet search over the current store would answer "which tab" in practice. Nobody has
  collected the questions the operator actually asks.
- How a mandate would be stored and restored. It would be a new record kind, and the board log's
  format only grows.
- Whether a pptmstr window can show a fleet-wide card without the rail's layout changing. Nothing
  here has been drawn.

---

## 2026-11-20: a run that used it before it was built

**Evidence:** `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` (written by the run's
coordinator; its tags **[obs]**, **[lead]**, **[inf]**, **[op]** are kept below, and § numbers are
its own), [the inventory against the tree](2026-11-20-the-coordinator-retrospective-against-the-tree.md)
(item F6), [the first three-lead run](archive/2026-10-24-first-three-lead-run.md), and
[the topology research](2026-10-17-two-leads-in-one-window-share-a-channel.md#evidence-from-the-channel-topology-research-r1-r5). Everything here is **read**
from those records and the working tree on `a28f951`; nothing was run. The operator's rulings are
**relayed** from the inventory and the link record: a builder session cannot read another
session's decisions, so the decision ids were not opened.

### The run's shape

- One coordinator and five leads: two service leads, an infra lead, a lab lead (paused most of the
  run) and a **hands lead** holding Slack, ticketing and `gh` (§1). Four days, about fifteen PRs
  across four repos, a production infrastructure apply.
- One link per (coordinator, lead) pair, no lead-to-lead links. That is the O2-star of
  [R4](2026-10-17-two-leads-in-one-window-share-a-channel.md#evidence-from-the-channel-topology-research-r1-r5), one level deep. The 2026-10-24 run's hub was
  a lead the operator turned into one by linking; this time the operator launched a session to be
  the hub.
- **No mandate existed.** The coordinator's powers were its own rung, its links, and whatever the
  leads chose to accept. Every limit the 2026-10-21 record wanted enforced was held, or not held,
  by convention.

### Against each step

1. **Fleet search in the UI: not built** (no search in `pptmstr/`, read). The run supplies the
   first collected question: "where are we", which the operator asked the coordinator and got
   "one ranked answer covering six sessions" (§4.7 [obs]). Its accuracy "depended on" fresh reads
   (§3 row 1). The answer was assembled by an agent from link mail and a state file, not from the
   store, so it does not say whether a deterministic search would have done.
2. **Read-only coordinator: done without a mandate, in two ways.** Over links, by asking leads.
   Over files, because the coordinator had "read access to sibling repos" (§1). pptmstr's
   containment denies Bash reads by a list (`gate/sandbox.py`), and the `Read` tool is bounded
   only where it touches pptmstr's own records (`gate.reach.records_read`), both read. So an
   agent's file reads already reach well beyond its project. A mandate's read scope would bound
   pptmstr's records, not files. The record's step 2 assumed a read
   that had to be granted; for files it is already given.
3. **Directing coordinator: done in full over links.** This confirms "Directing is the shape
   pairs-only was built to allow". The costs r4 priced all appeared:
   - **a hop per exchange:** state changes sent `quiet` were not read before the coordinator
     asked for the same state, so round trips doubled (§2.1 [obs][lead]);
   - **references across channels:** messages cited ids from other channels that the recipient
     could not read, costing the hands lead a round trip each (§2.1 [lead]);
   - **a single point of failure:** at least two coordinator compactions and one restart (§1,
     §5). r4 S-g puts every pair's traffic behind a downed star coordinator. What kept the run
     resumable was a per-initiative state file with a Pending table and a verbatim ruling log
     (§4.8, §5), kept by hand.
4. **Proposals for spawns and privilege changes: not built, and not needed by the run.** The
   operator launched and linked every session by hand, in two steps (U4). Nothing a coordinator
   proposed was a spawn or a rung change.
5. **Bounded auto-approval: not built.** Leads did ask for auto-approval, but of read-only
   *commands* (`git fetch`, `gh pr view`, CI status; §2.2 [lead]), not of coordinator acts. That
   is the command-policy design (inventory D2), not this step.

### Against each pitfall

| Pitfall (2026-10-21) | What the run showed | What it says about the mechanism |
|---|---|---|
| **Overreach** | The hands lead posted under "coordinator relays are pre-approved", and the operator refused one routine post and one free-text reply (§3 row 7). Advice to change the operator's own account removed the operator's way to undo it (§3 row 5). A "GO" went out before the operator's ruling had settled (§3 row 3). | Row 7 is a **grant one agent asserted on another's behalf**, which is what the record meant by "anything outside the mandate is refused, not just reviewed". With no mandate there was nothing to refuse against. Row 5 is outside any scope the record named: advice to the operator about the operator's own permissions. The undo path is the commands design (inventory D3). |
| **Context muddling** | Stale merge, deploy and decision state was relayed four times (§3 row 1). A parameter of service B was relayed as a fact about service A (§3 row 2). Ruling wording and read marks were lost to compaction (§5). The state file grew from 17 KB to 36 KB in a few hours (§4.8). | The record's remedies (read summaries, pull, hold routing state rather than the work) held: the state file was routing state. What failed was something the record did not predict, **stale routing state**: it was read once and relayed later without being read again. Basis on messages (inventory A1), `as_of` and `supersedes` (B3) and a pending call (B4) address it. Pulling also cut the other way: quiet mail that was never pulled got asked for again. |
| **Confusion with feature coordinators** | Two coordinators were live on the same leads: the operator started a new coordinator and new leads and relinked them while the old coordinator still held links to the old leads. Both instructed the old and new service-B leads on one PR within an hour, and the two heads matched only by luck (§2.6, §3 row 12 [obs]). | This was two **instances** of one coordinator, not a feature scope against a fleet scope. "Never a silent override" had no mechanism, and the operator has put successors out of scope (rulings below). A lead with two directing peers cannot tell that is wrong unless it is told to ask. |
| **Gate fatigue** | The coordinator alone issued 10 commands. One build took 5 sequential commands (§2.2). There were up to 3 open commands per session, and decisions and command approvals were the operator's main inputs (§8). U5 and U6 are about reaching those inputs. | It arrived as predicted, through **commands**, not through coordinator proposals (step 4 does not exist). Measuring it before step 5 is still right. The metrics design (inventory F8) is where the count comes from. |
| **Which instruction wins** | To leads, relayed operator directives looked the same as the coordinator's own suggestions (§3 row 6). Leads re-confirmed relayed rulings in their own panes, and once the operator answered differently there than the coordinator had relayed (§2.3 [lead]). The infra lead got "how fast?", "GO", "don't branch", then a different GO a day later (§3 row 3). | "The operator always wins" held, but only because leads re-asked. Two leads named it as their rule: the lab lead's "Stop doing: relaying operator directives second-hand", and the infra lead's "irreversible and production rulings in the lead's own pane" (§6). The operator then ruled on the mechanism (`dq-60150a946159`, below). |

Not predicted by the record: a link dropped while it held a message, and the message was never
delivered (§2.6 [lead]). The link record answers that.

### The operator's rulings, 2026-11-20

Quoted as relayed by the inventory and the link record. Each ruling is followed by what it changes
here.

- **`dq-60150a946159`: how a ruling reaches every lead it concerns.** "No. A ruling goes to the
  link and the sessions need to know how to propagate. Lean into the LLMs in this case."
  - No operator-authored ruling object, and nothing forwarded into a lead's pane.
  - Decided 12 (no leak across channels) and the 2026-08-15 refusal to copy operator prompts into
    a pane both stand.
  - The 2026-10-21 "the coordinator should be told of the operator's direct instructions" now
    happens through leads carrying rulings across their links, which is briefing and not a
    primitive. That briefing is boarded as `prop-1`.
- **`dq-9c155bbf34f9`: leads seeing links beyond their own.** "Each lead knows it's own links and
  can report. A survey from a coordinator should be able to gather a full view of the call
  graph."
  - Discovery is the link stands.
  - A coordinator learns the graph by asking each lead for its own links (the report is `link-4`;
    the briefing is `prop-1`).
  - This settles how step 2 reads the *link graph*. It does not settle a read of boards or digests
    beyond the coordinator's links. That stays an open question, below.
- **Links belong to session instances; successors are out of scope** (no decision id; given in
  conversation and recorded in [the link record](2026-11-20-a-link-owns-its-conversation.md),
  "Scope the operator set").
  - "let's leave out successors. Links are specific to instances of sessions for now"
  - "Forks are unique and shouldn't inherit at this point."
  - A retire or transfer primitive for the run's colliding coordinators (§3 row 12) is not built.
- **A link owns its conversation** (no decision id; the link record's D1 to D3).
  - "From my vantage point C is larger but is the right shape and persistent."
  - "Let's do a breaking change where no migration is needed. For an old session I was to be able
    to just relink using the new system."
  - "Upon reading, this seems more natural to me." This is D3: mail is visible whichever side
    resumes.
  - For a star this changes the single point of failure: the hub's mail survives in the link, not
    in its own board log.
- **`dq-9db2baeaa1e5`: connector tools in unattended sessions.** "Keep refusing. That's the point
  of "hands" with coordinator linkages."
  - An unattended coordinator reaches connectors through a linked hands lead, never itself.
  - The hands lead is designed separately (inventory F4).
- **`dq-2ebab8bd1d9e`: void.** "Void." It voids `dq-cc46ce1ba451`, which proposed stripping Decided
  12 for references across links. So §2.1's unreadable references stay unreadable by design.

### What is superseded, and what stands

- **Superseded:** the *mechanism* in "Which instruction wins": the coordinator is no longer to be
  "told" by pptmstr. The leads propagate rulings (`dq-60150a946159`).
- **Qualified:** "Finding doesn't fit yet" and step 2. For the link graph, finding is a survey over
  links (`dq-9c155bbf34f9`). For files, an agent's read already reaches every sibling repo.
- **Stands, with evidence for it:**
  - "Authority stays with each lead's board". Nothing in the run declared onto another lead's
    board.
  - "A coordinator can propose a privilege change but never apply one". §3 row 7 is the failure
    it guards against.
  - "The coordinator reads summaries … pulls".
  - "Each step stands alone". Steps 2 and 3 ran with step 1 unbuilt.
- **Stands, with no mechanism and part of its scope removed:** "two mandates' directives colliding
  … a decision for the operator". The collision happened between instances, and successors are out
  of scope.

### Open questions, revised

The four from 2026-10-21, with the evidence on each. None is answered by a ruling.

- *Transcripts, or titles, boards and digests?* The run answered "where are we" without
  transcripts, but from the coordinator's own state file and link mail, not from the store. Not
  settled.
- *Only point the operator to a session, or also act?* In practice the operator had the
  coordinator act (direct leads, route connector work through hands). That is conduct, not a
  ruling.
- *One coordinator per window, or per project?* The run had one coordinator across four repos, so
  per window in practice, and briefly two by accident.
- *The name.* Unchanged.

New:

- **May a coordinator read boards and digests beyond its links?** `dq-9c155bbf34f9` covers the
  link graph only.
- **What does a lead do when two linked peers direct it differently?** The proposal below is
  briefing (ask the operator with a channel decision, never pick). Whether that is enough without
  successors is the operator's call.
- **Does a mandate become a record at all?** The rulings lean toward the LLMs and away from
  primitives. A mandate's scope and powers could be written into each link's charter, which
  already exists, is typed by the operator and is shown to both leads behind the operator's mark
  (`channels/text.py`, read). A charter is text and refuses nothing. The record's line between a
  delegate and a superuser needs a refusal, and a refusal needs a record.

### Proposals (a builder's; not decided)

- **P1: brief a hub, don't build one.** Most of the run's failures came from conventions a lead
  could have been told to follow, and these four are not in `prop-1`:
  - relay state only from a read made in this turn, saying when and where it was read;
  - never call a request pre-approved because of who sent it;
  - when two peers' directives conflict, raise a channel decision and do not pick;
  - say "GO" only after the operator's answer exists. This one `prop-1` already covers.
- **P2: the charter as the mandate's text, for now.** The operator writes a coordinator's terms
  into each link's charter. It costs nothing to build. It is advisory, and the record should say
  so wherever it is used.
- **P3: a mandate record waits.**
  - It is a new record kind, and the board log's format only grows.
  - Its first enforced power would be refusing step 4's proposals, and step 4 does not exist.
  - Build it when a coordinator first gets a power that has to be refused, not before.

### Build plan: what would now be built first

**Already boarded this round, and the prerequisites (not repeated here):**
- `link-1` to `link-4` and `close-1`: the link owns its conversation, basis on peer messages, a
  lead's own-links report, re-readable history, wakes that tell questions from acks, and a confirm
  when a link closes with mail on it.
- `prop-1`: the ruling-propagation and survey briefing.
- Designs:
  - `des-msg`: `supersedes`, `status`, `as_of`;
  - `des-pend`: `read_pending` and pausing a link;
  - `des-cmd`: command grants, `writes:` and the undo path;
  - `des-hands`: the hands lead;
  - `des-metrics`: operator load, to be measured before step 5.

Each row below waits on the tasks it names.

| Task | Files | Waits on | Must not break |
|---|---|---|---|
| **M1: a lead with several links is briefed as a hub** (P1's three new lines). Keep it short; every lead reads it on every launch. | `pptmstr/templates.py`, `tests/test_templates.py` (the file `prop-1` writes) | `prop-1`, `link-4` (tool names) | "No briefing line grants, or tells a lead to assume, a power its session's policy does not give it." |
| **M2: a fleet search design (step 1).** Collect the operator's actual questions first ("where are we" is one), then decide what the store answers without an agent. | `planning/<date>-fleet-search.md` | none | "The search reads only what the window already shows the operator, and runs no agent." |
| **M3: the operator-load baseline for a coordinated run.** It counts operator prompts per coordinator act and commands per PR, read against write, from the records `des-metrics` names. | from `des-metrics`'s build plan | `des-metrics` | "Every count names the record it was computed from." |

**Not first, and why:**
- **The mandate record (P3):** nothing yet needs refusing.
- **Retire or transfer:** successors are out of scope by ruling.
- **A ruling primitive:** refused by `dq-60150a946159`.
- **Bounded auto-approval (step 5):** M3 has not measured anything yet.
