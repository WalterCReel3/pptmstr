# A provider publishes its contract, and a consumer builds against a version

**Dated:** 2026-11-20 · **Status:** design, not built, nothing boarded. Every R below is a
proposal by the builder who wrote this record (board task `des-contract`) and is **not** decided by
the operator; the operator has said nothing about contracts in this round. · **Found by:** inventory
item F7 of [`2026-11-20-the-coordinator-retrospective-against-the-tree.md`](2026-11-20-the-coordinator-retrospective-against-the-tree.md),
from `~/Documents/pptmstr-coordinator-retrospective-2026-11.md` §3 row 4 and §4.4. · **Builds on:**
[`2026-11-20-a-link-owns-its-conversation.md`](2026-11-20-a-link-owns-its-conversation.md) (the
"link record"; its R3 subdirectory rule is what makes this storable) and the deliverables exchange
of [`2026-10-17-two-leads-in-one-window-share-a-channel.md`](2026-10-17-two-leads-in-one-window-share-a-channel.md)
("Separate and unchanged: a deliverables exchange"; proposed there, never built). · **Evidence:**
HEAD `a28f951`, read in a worktree other builders were writing. Every code citation is **read**
(symbol names given; line numbers drift). The retrospective's counts are **relayed** from its
author. Nothing was run.

## The problem, from the run

- §3 row 4 [obs]: "Two provider shapes changed after consumers built on them." Mechanism: "Relayed
  shape treated as final." Each cost a commit (§2.1). The retrospective names two candidate
  primitives: "`status: provisional|confirmed` on contract messages; or a shared contract file per
  interface owned by the provider and diffable by the consumer."
- §4.4 [obs], what worked: "Settled contracts relayed with source ids and heads, so consumers built
  immediately and diffed against the provider PR before pushing. Both consumer PRs caught nothing
  at diff time, meaning the contracts held."
- §1: the topology was a star. "one link per (coordinator, lead) pair. No lead-to-lead links." The
  provider and consumer of each contract were two service leads, so every contract crossed the
  coordinator (§3 row 2: "Facts lose their provenance across two hops").
- Service B's survey rule (§6): "Every relayed fact carries its source id and status; nothing built
  as final until confirmed in code."

So the working practice had three parts: a **pin** (source id and head), a **status** (settled or
not), and a **check before push** (diff against the provider). Row 4 is what happened when the
status was missing. Nothing in pptmstr today carries any of the three: no `exchange`, `publish` or
`deliverable` tool exists (grep of `pptmstr/`; the hits for "deliverable" are
`Snapshot.peer_deliverable` and the fake driver).

## Q1 — Is a status on messages enough, or is the exchange the answer?

**R1 — Both, for different things: a message's status for facts, a published contract for
shapes.** `des-msg` (B3, held by another builder as this is written) designs `status` on peer
messages. That is the right home for a stated fact: "X is merged", "the operator ruled Y". It is
not enough for an interface shape, for three reasons:

1. **Nothing to pin.** A status on a free-text message says "confirmed" about prose. The consumer
   cannot say which bytes it built against, and the provider cannot say which bytes changed.
2. **Nothing detects a later contradiction.** A provider who confirms a shape and later sends a new
   message with a different one has made two messages; nothing connects them unless the sender
   remembers `supersedes`. §3 row 4 is exactly a shape changing after the consumer built on it.
3. **Nothing to diff.** §4.4's check was a diff against the provider's head. A message has no head.

A contract version has all three: it is bytes with a hash, versions of one name are ordered by
pptmstr, and two versions can be diffed. The status then lives **on the version**, so a shape has
one status in one place. A message refers to a contract as `name@vN` instead of restating it. The
boundary was sent to `des-msg`'s holder as a concern; if that record lands on status-on-messages
for shapes too, the two disagree and the operator picks.

**Cost:** a second mechanism. The cheaper alternative, status on messages only, would have flagged
row 4's shapes as provisional if the provider had marked them so, and it would not have caught a
confirmed shape changing. The retrospective's own candidate column names both; this record takes
the second because §4.4's practice already was the second, done by hand.

## Q2 — Where a published contract lives

**R2 — Under the link it is published on, in a subdirectory of the link's directory:**
`channels/<name>/<link-id>/contracts/`, beside the link record's `messages/`. The link record's
D1 (operator: the conversation belongs to the link) puts what one lead says to another under the
link; a contract is something one lead says to another, so it follows. The link record's R3 is
why it is a subdirectory: a build from before this change sweeps a link whose log holds a kind it
does not know (`facts.owes_close`), its reader takes only names spelled like a record
(`journal/files.py` `_ordinals`), and its listing goes no deeper than `<name>/<link-id>`
(`FileChannels._links_under`). A subdirectory is invisible to every existing build. `link-1`'s test
that a `messages/` subdirectory leaves an old build unaffected covers `contracts/` by the same
rule; the build task below extends it to name both.

Layout, proposed:

```
channels/<name>/<link-id>/contracts/
    <contract-name>/
        log/            numbered records, one journal (published, confirmed, read)
        v1/<files>      the bytes as published, copied, never rewritten
        v2/<files>
```

**R3 — Copy, never hard-link.** 2026-10-17 said "hard-links or copies". A hard link shares the
inode with the provider's file, so a provider (or its editor) writing the file in place rewrites
the published version under the consumer. A version that can change is not a version. Copying
costs disk for large artifacts; the operator has said of message history "I'm not worried about
the data set" (link record), which is about messages, not files, so a size bound is O2.

**R4 — A version is immutable, and the only way to change a contract is a new version.** No
withdrawal of a version. A provider who published wrongly publishes N+1 (status provisional) and
says why in the manifest.

**What a link-scoped home costs.** A link belongs to two session instances (link record, scope),
so a contract dies with its link's liveness: a relinked pair starts with no contracts, and the
old link's directory is still on disk and unread. That matches the operator's ruling that
"Links are specific to instances of sessions for now". A contract that should outlive sessions
(a long-lived API spec) belongs in the provider's repository, where it already is; the exchange
carries a version of it between two sessions.

## Q3 — What a version pins

**R5 — The bytes are the identity; the commit is the provider's claim about where they came
from.**

- **Identity:** for each file, the SHA-256 of its bytes, and the git blob id of the same bytes
  (`sha1("blob <len>\0" + bytes)`), both computed by pptmstr in-process from the copy. Versions of
  a name are numbered by pptmstr (`v1`, `v2`, …) in the order they land.
- **Provenance:** an optional `commit` and `repo` the provider states, shown as the provider's
  claim (like `basis`), never as pptmstr's.

Why not pin a commit: squash merges were the norm in the run (§4.5 notes "a squash merge dropping a
contributor's authorship"). A squash gives the file a new commit and the same blob, so a pin to the
PR head goes stale at merge while the blob still matches. Uncommitted artifacts (the 2026-10-17
case: screenshots in a gitignored folder) have no commit at all.

Why the git blob id as well as SHA-256: it lets the **consumer** check the provider's claim with
its own read-only git, inside its own sandbox: `git -C <provider-repo> rev-parse <commit>:<path>`
equals the blob id, or it does not. That is §4.4's diff-against-the-head, made checkable. It holds
for SHA-1 repositories; a SHA-256 repository has a different object id for the same bytes (O5).

Why pptmstr does not run git to fill in the commit: `worktree._git` runs git outside the sandbox,
and git in an agent's tree executes what that tree's configuration names (`core.fsmonitor`, hooks).
`worktree` runs it only in a directory the operator chose. Running it at an agent's request in a
tree the agent writes would be code the agent controls running uncontained. So the commit stays a
claim, and the blob id is what makes the claim checkable without pptmstr running anything.

## Q4 — Status, and who sets it

**R6 — Each version is `provisional` or `confirmed`; only the publisher sets either.** Publish
defaults to provisional. `confirm_contract(link, name, version)` records a confirmation of an
existing version without new bytes. Authority stays with the provider, as authorship of a message
stays with its sender (link record R6). A new version published after a confirmed one is shown to
the consumer as **changed after confirmation**, the exact event of §3 row 4, so it is never
mistaken for routine churn.

## Q5 — How a consumer learns a contract changed

**R7 — Publishing is a message on the link.** `publish_contract` appends a record to the link's
conversation as well as the contract's own log, so delivery, the wake, held mail when the consumer
is down, and history (link record R5, R7) all apply with no second path. The message is pptmstr's
text (name, version, status, files with hashes, the provider's stated commit) followed by the
provider's manifest quoted as agent text (`| `).

**R8 — Reading a version is the consumer's acknowledgement of it.** `read_contract(link, name,
version=None, into=None)` returns the version's hashes, status, manifest and the history of
versions, and records that this member read it. The bytes reach the consumer through the tool,
never by a path into `channels/`, which the link record's R9 closes to every session (see O1): a
text file's content comes back in the reply, and with `into` pptmstr copies the version's files to
a directory inside the caller's own region, refused where the caller could not itself write. So the
2026-10-17 rule "Neither side writes into the other's tree" holds: pptmstr writes only into the
reader's tree, at the reader's request. The store derives "a newer version exists than the one you
last read" per member, and that is:

- in the consumer's wake line, apart from acknowledgements (inventory B6);
- an item in `read_pending` (B4, `des-pend`);
- on the link's card line for the operator.

No explicit "I built against vN" call. Reading is what pptmstr can observe; building is not, and
a pin the agent types is one more claim. The cost is that a consumer that read v2 and built on v1
is not caught; §4.4's check before push catches it, and the briefing says to do it (R11).

*As built (ct-2b, 2026-11-22; the design is a builder's, agreed by the lead):* the store keeps no
fold of its own. After each contract write lands (a publish, a forward, a confirm, and a read
whose `ReadBy` landed), the bus re-reads the contract's journal from disk and hands the store the
whole folded contract in a `ContractsRead` intent (`bus._project`); at startup `app._read_contracts`
reads every restored link that is not withheld and carries the folds on `ChannelsRestored`. The
store puts each fold in `Snapshot.contracts[link][name]` and never re-folds, so what a member is
shown is disk's fold and not a second one that could drift. "Newer than you read" and "changed
after confirmation" are derived from it per member (`Snapshot.contract_standing`), as is R10's
"forwarded an older version" (`Snapshot.forwarded_behind`); neither is stored.

`model.py` holds the fold through Protocols (`ContractFold`, `ContractVersion`,
`ContractOrigin`), not `channels.contracts.Contract`: even a type-only import of the class closed
an import cycle (model → contracts → boardlog → command → model), and `contracts` reads the disk,
which the store may not reach. mypy checks the real class against the Protocols structurally.

Two calls on one contract each read the journal after their own append, and their intents can
arrive in either order, so a fold is placed only where it covers the one held
(`model.contract_covers`: every version held is placed with the same number, publisher and files,
no confirmation is lost, no member's read goes backwards). **Assumed:** the journal is
append-only, so of two reads the later folds at least what the earlier did. A read that comes back
short (a transient read error, or a record a concurrent writer appended that one read places and
another does not) breaks that, and the guard then keeps the fuller, older fold: the store can show
a version the latest read did not place. The lead kept it so, because a version an earlier read
placed is on disk and the short read is the anomaly. If strict last-read-wins is ever wanted, the
alternative is a read sequence number the bus stamps on each `ContractsRead`.

**R9 — The check before push is one call.** `read_contract(link, name)` with no version gives the
latest, and the reply opens with whether it is newer than what the caller last read and whether it
changed after confirmation. The diff is the agent's: it copies both versions into its own tree
with `into` and diffs them with its own tools.

## Q6 — The star: a contract that crosses a coordinator

Every contract in the run crossed the coordinator. Two ways to carry one:

**R10 — `forward_contract(from_link, name, version, to_link)`:** a member of both links copies a
version onto the other, where it becomes that link's next version of the name, stamped with its
origin (source link, source version, publisher session) by pptmstr. Same bytes, same hashes, so a
consumer two hops away can see that what it holds is what the provider published, which is
§3 row 2's loss of provenance across hops closed by construction. When the source publishes a
newer version, the forwarder is told it forwarded an older one; the far consumer is told only when
the forwarder forwards again.

That last clause is deliberate. Decided 12 of 2026-10-17 says "No leak across channels: a lead on
two channels doesn't carry a decision from one into the other", and the operator, answering E1
(`dq-60150a946159`): "A ruling goes to the link and the sessions need to know how to propagate.
Lean into the LLMs in this case." Forwarding is a member's act, never pptmstr's; nothing becomes
readable on a link without a member putting it there. Whether a forward tool is itself the kind of
carry Decided 12 refuses is O3.

The alternative is for the operator to link provider and consumer directly for the contract
(pairs are allowed; the run simply had none). That needs no forward and costs a link per pair of
leads that share an interface.

## Q7 — What publish may copy

**R11 — `publish_contract` copies only files the publishing session could itself read, and is gated
like `send_to_peer`.** pptmstr copies outside the sandbox, so without a bound it is a way for a
session to move a file it cannot read (a credential, another session's records) into a place its
peer can. Each path is resolved with symlinks followed and refused when `gate.reach.records_read`
would name it, when it is outside the session's own region, or when it is not a regular file. On a
reviewed rung the call parks as a peer message does, showing the files and their sizes; the
sender's rung governs (2026-10-17 Decided 1).

*Addition (ct-2s, 2026-11-22; a lead's decision, made because the session ran unattended, not
the operator's):* "outside the session's own region" says nothing for a session whose directory
is the home directory, and a contract can reach a peer under `AUTONOMOUS` with nobody reading.
So `publish_contract` also refuses a source, after symlinks are followed, that is under one of
the paths the sandbox keeps from a session's `Bash` (`gate.sandbox.DENIED_CREDENTIAL_FILES`:
`~/.ssh`, `~/.aws` and the two Claude credential files; the records and links' logs were refused
already). When the session's directory is the home directory or contains it, it also refuses any
path with a dot-name component under the home directory. A project's own dotfiles (`.github`)
below a project directory are not refused. The refusal names the rule and the path, never the
contents (`gate.reach.published_secret`, asked in `bus._unreadable`). The session can still
`Read` those files itself. What this closes is handing them to another team.

*As built (ct-2b, 2026-11-22), the publish message's mark:* R7's message travels as a peer message,
and a `send_to_peer` can write any subject and body, including the announcement's words. So
whether a message is pptmstr announcing a publish is carried by a mark only pptmstr sets:
`Concern.contract` (`"name@vN"`, built by `model.contract_mark`), set on the `PeerSent` in
`bus._announce` and taken as an argument by no tool. It is written to the link log as
`MessagePosted.contract` (`channels/facts.py`) so it survives a restart; a record without the key
reads as a lead's message, and a mark that names no version is not placed. The reader's header
("PPTMSTR'S NOTICE: contract X@vN landed on this link", `channels.text._contract_notice`) is drawn
from the mark alone, and a marked message's subject is not shown; an unmarked message is headed as
the sender's words whatever its subject says. `ui/detail.py` and the other operator surfaces draw
from the same mark under ct-4n.

**R12 — Briefing.** The lead briefing (`templates.py`) gets three lines: publish a shape you own
before a peer builds on it; refer to it as `name@vN`, never restate it; call `read_contract` before
pushing work that consumes one.

## Open

- **O1 — who can read a link's files at all: answered by the lead, built by `gate-1`.** At HEAD
  `gate/reach.py` `_RECORD_ROOTS` is `("sessions", "boards")`. `channels/` is not a records root,
  `Read` is in `gate/tools.py` `AUTO`, and the sandbox denies only the sessions directory to `Bash`
  (`gate/sandbox.py` `denied_records`), so any session can read any link's directory by path
  (read, not run). Found while writing this record and sent to the lead, who recorded it as R9 of
  the link record (a lead's requirement, not an operator decision) and boarded `gate-1`:
  `channels/` is closed to `Read`, `Glob`, `Grep` and `Bash` for every session, and links are read
  only through the peer tools, which check membership. Contracts under the link inherit that
  closure, which is why R8 hands over bytes through the tool and never a path. What stays open is
  whether `gate-1` lands as described; ct-2 waits on it.
- **O2 — size.** A bound per file and per version, or none. Screenshots and loops (2026-10-17) are
  megabytes; API schemas are kilobytes.

  *2026-11-22, the lead's bound (a team decision, not the operator's):* a version's files total at
  most 10 MiB (`channels.contracts.MAX_VERSION_BYTES`), refused before anything is copied and again
  if a file grows past it while it is copied. Contracts are interface files and nothing in this
  record needs more; pptmstr does the copy outside the sandbox at an agent's request, so an
  unbounded one is a way to fill the operator's disk. Per version, not per file. A screenshot set
  over the bound is O4's directory case and is not built.

  Two related rules came out of building ct-1 and ct-2. A version whose bytes landed and whose
  record did not (its append failed `_RECORD_TRIES` times) does not block later versions: the fold
  places the next recorded version past the skipped number, and `read` names the skipped directory
  as bytes without a record. Version directories are mode 0700 and owned by pptmstr, and a member
  gets a version's bytes only through the contract tools.
- **O3 — is `forward_contract` the carry Decided 12 refuses?** This record argues not (a member's
  explicit act, origin stamped, nothing read across links by pptmstr), and the operator decides.
  Without R10 the star needs a direct link per provider/consumer pair.

  *2026-11-20, ruled (`dq-3cc314c523f9`):* asked whether a coordinator may forward a provider's
  published contract to a consumer on another link, stamped with its origin, and whether a
  message's "as of" may point at a message on another link (its time, not its content): "Yes. to
  both". O3 is settled: forwarding is not the carry Decided 12 refuses, and ct-3 is boarded.

  *2026-11-22, provenance across hops (ct-3b; a lead's decision, made because the session ran
  unattended, not the operator's):* ct-3 stamped only the immediate hop, so in A→B→C the version
  on C named B's forwarder as its publisher and who authored the interface was lost two links out;
  the hashes still matched at every hop, so identity held and authorship did not. A forwarded
  version's origin now carries the chain: forwarding a version that itself has an origin keeps that
  origin's hops ahead of the new one (`contracts.Origin.earlier`), so `Origin.first` is always the
  link and session that published it. The origin's own fields stay the immediate source, and the
  check is unchanged: a member forwards only from a link it is on, checked against the immediate
  source, and a re-forward is compared against the immediate source too. `read_contract`, the
  listing, the forward message and the confirm refusal name the first publisher first. A one-hop
  origin is written without the chain key, byte for byte as before, and a record written before
  chains reads as one hop. The chain is copied from the source's journal, which pptmstr wrote and
  no session can write (O1), never from the forwarder's call.
- **O4 — directories.** Files only, or a directory published whole (a generated client, a
  screenshot set). Files only is proposed for the first build.
- **O5 — SHA-256 git repositories** need the blob id in that object format. Whether any repo the
  operator runs is SHA-256 is not known; the first build computes SHA-1 blob ids and says so.
- **O6 — a contract's lifetime against a relink.** A relinked pair starts empty (R2). Whether the
  relink should offer to forward the old link's latest versions is the same question as a
  successor inheriting links, which the operator left out ("let's leave out successors").

## Not doing

- **pptmstr running git** in an agent's tree to fill in or verify a commit (R5's reason).
- **A version that can be edited or withdrawn** (R4).
- **An explicit "built against" pin** (R8's reason).
- **Contracts outside a link** (`~/.config/pptmstr/exchange/<channel>/…` as 2026-10-17 put it). A
  path keyed by channel name is the "one log per name" shape 2026-10-17 Decided 9 replaced with one
  log per link; a name is reused after a close.

## Build plan

Every task waits on the link record's build (`link-1`, `link-2`, `link-4`) and on `gate-1` (O1).
None is boarded.

1. **ct-1 — storage.** A contract journal and version directories under
   `channels/<name>/<link-id>/contracts/<contract>/`; records `contract-published` (files, sizes,
   SHA-256, blob ids, status, stated commit and repo, manifest, origin), `contract-confirmed`,
   `contract-read`; copy, never link. Files: `pptmstr/channels/contracts.py` (new),
   `pptmstr/channels/log.py`, `tests/test_channels.py`, `tests/test_contracts.py` (new).
   **Must not break:** a build from before this change reads, lists and sweeps a link directory
   holding `contracts/` exactly as one without it; a published version's bytes never change.
2. **ct-2 — store and tools.** `publish_contract`, `read_contract`, `confirm_contract`; restore at
   startup with the link's conversation; the publish message on the link (R7); "newer than you
   read" and "changed after confirmation" derived per member (R8); refusals of R11. Files:
   `pptmstr/bus.py`, `pptmstr/intents.py`, `pptmstr/model.py`, `pptmstr/store/__init__.py`,
   `pptmstr/channels/text.py`, `pptmstr/gate/reach.py`, `tests/test_contract_tools.py` (new).
   **Must not break:** no file a session could not itself read is ever copied out, no file is
   copied in (`into`) where the caller could not itself write, and a member never reads a contract
   of a link it is not on.
3. **ct-3 — forward** (R10; only if O3 is answered for it). Files: `pptmstr/bus.py`,
   `pptmstr/channels/contracts.py`, `tests/test_contract_tools.py`. **Must not break:** a forwarded
   version's bytes and hashes equal its source's, and its origin is pptmstr's stamp, never the
   forwarder's text.
4. **ct-4 — surfaces.** The wake line, `read_pending` (with `des-pend`'s build), the card's link
   line, the DETAIL thread row for a publish. Files: `pptmstr/waketext.py`, `pptmstr/ui/detail.py`,
   `pptmstr/ui/rail.py`, their tests. **Must not break:** a version changed after confirmation is
   never shown the same as routine churn.
5. **ct-5 — briefing** (R12). Files: `pptmstr/templates.py`, `tests/test_templates.py`. **Must not
   break:** the briefing names no tool this build does not have.
