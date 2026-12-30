# A link can name a local file, and a click on it never runs anything

**Dated:** 2026-12-23 ·
**Status:** design, built, and reviewed by a non-writer. Product choice 1 is answered; choice 2
was delegated by the operator to the lead, who chose B (§7.2); choices 5, 6 and 7 are settled by
the session as conservative and reversible; choice 3 is answered ("Open original with scripts",
§7.3) and so is choice 4 ("Same as attended", §7.4). The technical choices are decided here, with their reasons
(§1 to §6). The risk that remains for a hand-off of the original file is stated in §3.8. What the
review found, the rule that holds for each finding, and what was left, with the reason, are §8;
a claim of safety in this record is of what the tests in §6.2 and §8.1 pin, and §8.3 lists what no
test or run reached. ·
**Origin:** the operator, 2026-12-23: "I need a pptmstr feature session for developing a way to
hyperlink local files like markdown or HTML (as examples but not limited to those)." ·
**Evidence:** `pptmstr/links.py`, `pptmstr/ui/typeset/{gate,views}.py`, `pptmstr/app.py`,
`pptmstr/model.py`, `pptmstr/templates.py`, `pptmstr/gate/sandbox.py`, `pptmstr/tree.py`,
`/usr/bin/xdg-open` (xdg-utils 1.1.3) and `xdg-mime` on this machine, and imscribe's
`ui/typeset_view.py` in `~/Source/imscribe` (that checkout says 0.2.0; pptmstr pins 0.3.0,
`pyproject.toml` line 38, so every imscribe claim below is of a nearby version, not the pinned one,
except what the lead checked in the installed 0.3.0: see §8) ·
**Engages with:**
[`archive/2026-10-20-an-address-in-a-reply-opens-in-its-handler.md`](archive/2026-10-20-an-address-in-a-reply-opens-in-its-handler.md)
(the gate this one stands beside), `2026-12-10-folder-trust.md` (a root list, not built in this tree).

**A destination that names a local file is claimed by a second gate, `pptmstr/localfiles.py`,
before `links.followable` is asked, and never reaches `links.follow`. `links.followable` keeps
refusing `file:`, bare paths and every application scheme, as the backstop. The second gate
resolves the destination against the session whose words it is, checks that the file lies under
a root, opens it once by file descriptor, and decides what it is from the bytes it read, not from
its name or from what `xdg-open` would make of it. The result is one of two things: handed to the
system's handler, or refused with a reason. Text, source and Markdown are handed over as the
ORIGINAL file, by the resolved absolute path pptmstr itself computed and re-checked (product
decision 1, answered "(b) for now": §7.1), and so is an attended session's HTML page (decision 3,
answered "Open original with scripts": §7.3), whose scripts then run in the operator's browser;
images and PDFs are handed over as a private COPY that pptmstr chose the name and type of. A
session nobody was watching is treated as one that was (decision 4, "Same as attended", §7.4); the
narrower treatment it was first given is still in the code behind named constants (§3.7). There is no viewer in pptmstr in this first build; it is
the likely later step, and the gate keeps a place for a View action. No text a model wrote is ever
an argument to a launcher: an original hand-off puts our resolved absolute path in the argv, and
a click starts nothing but the system opener, only after a confirm that shows the path, the type
and the handler. What remains true of an original hand-off is a race the handler leaves open,
narrowed and stated in §3.8, and not closed.**

How to read the attributions. **[ran]** means the writer of this record executed it. **[read]**
means the writer read the file this session. **[relayed]** means the task brief's claim, not
re-checked. **[unverified]** means nobody checked it, and it is not a premise. **[judgement]** is
an opinion, labelled as one.

---

## 0. What the tree says

- **The gate.** `links.followable` (`pptmstr/links.py`, `followable`) follows only
  `ALLOWED_SCHEMES = {http, https, mailto}` and answers "the destination has no scheme" to a path
  and "the file: scheme is not followed" to a `file:` URI. The reason is in the module docstring: the
  opener dispatches on type and a model wrote the destination [read]. `follow` builds
  `[xdg-open|open, destination]` and starts it through `_spawn`, which refuses an argv whose
  destination starts with `-`, uses no shell, puts the streams on DEVNULL, starts a new session and
  reaps the child on a thread [read].
- **The wiring.** `app.main` installs `typeset.follow_links(links.follow, refusal=links.followable)`
  once, before the loop (`pptmstr/app.py`, "A click on a link in any markdown view goes through the
  link policy", line 9056) [read]. It is **one handler for the process.** `_Followed`
  (`pptmstr/ui/typeset/views.py`, line 257) is called with the destination string and nothing else:
  no view, no session. `_show_view` sets `view.on_link` on every draw (line 2340) and
  `_say_a_refusal` (line 2355) asks `followed.refusal(hovered)` **on the frame thread on every
  frame the mouse is over a link** [read]. So the refusal function may do no filesystem work, and the
  handler has no way to learn which session's reply was clicked.
- **The reader.** `gate._reader` (`pptmstr/ui/typeset/gate.py`, line 837) puts pptmstr's rules on
  the library's one shared markdown-it parser. `_bare_addresses` (line 1031) links bare `http(s)://`
  only. `_show_destinations` (line 1183) writes `(href)` after any link whose text is not its
  destination. The parser is called by the library as `parser.parse(source)` with no `env`
  (imscribe `markdown_rules.py`, lines 673 to 679), so **a rule cannot be handed per-document
  context** except through a module-scoped variable [read]. A settled text is read by exactly one
  call of pptmstr's, `gate.read` (`gate.py` line 573, called at `views.py` line 1205); the library
  reads a stream's text inside its own calls [read].
- **One ink.** imscribe inks every link in a view with one palette colour, and only when the view
  has a handler (`_link_color`, `ui/typeset_view.py` line 2405). There is no per-link style. What the
  hit test answers is the destination (`hovered_link`, line 2729) [read, imscribe 0.2.0]. The lead
  found `_link_color` and `hovered_link` still in the installed 0.3.0, and that it still calls
  `parser.parse(source)` without a user `env` [read by the lead; relayed here, not re-read]. So
  "mark a missing target" cannot be a colour; it is text in the link, or a tooltip.
- **Which session wrote a reply.** `AgentRecord.cwd` (`model.py` line 2561, inherited by
  sub-agents) and `session_base` (line 2575, `tree.session_base`: that directory resolved) and
  `policy` (line 2611) are on `AgentRecord`; `granted_policy()` (line 2764) also answers for a
  recalled one [read]. The transcript pane has the record when it draws
  (`transcript_pane.draw`, `record := snap.get(selected)`, line 1742), but it passes no record to
  `typeset.document`/`stream` (`_draw_run` line 2259, `_draw_generation` line 2462). The markdown
  runs there are `OUTPUT` and `REASONING` only (`_MARKDOWN_KINDS`, line 327): the session's own
  words. The operator's prompts, notices and tool output are literal views and never carry links
  [read]. Other panes that set model-written markdown (`detail.py`, `inbox.py`, `brief_pane.py`)
  likewise hold no session handed to the seam.
- **Attended or not.** `templates.runs_unattended(policy, interactive)` (line 323) is "policy is
  `AUTONOMOUS`, or no operator is attached". `channels/text.py` (`_can_do_lines`, line 1269) says
  "unattended" for `Policy.AUTONOMOUS` from the record. `interactive` is a `driver.AgentSession`
  attribute and is **not on `AgentRecord`** (no match in `model.py`) [read]. So at render time only
  `policy is AUTONOMOUS` is known; "no operator attached" is not.
- **Folder trust is not here.** `planning/2026-12-10-folder-trust.md` is "stopped over budget";
  `Settings.trusted_folders` is not in `pptmstr/settings.py` [read].
- **Parts that exist and are reused:** `tree.placed` (resolves symlinks, one answer for a loop on
  every Python), `tree.session_base`, the component-wise `is_relative_to` comparison of
  `tree.lies_inside_checkout`, `gate.sandbox.DENIED_CREDENTIAL_FILES` (line 68) and `denied_records`/`denied_channels`,
  `links._spawn`, `app._not_done`/`_draw_not_done` (a modal that waits for other modals),
  `bridge.submit` and `serialworker` (work off the frame thread), `grant.py`'s habit of taking
  `realpath` as a parameter so the policy stays pure [read].
- **What the build added, by name** (the list is §6.1's; this is where to look). The core is
  `pptmstr/localfiles.py`; the shell is `pptmstr/localfiles_shell.py`, whose `LocalFiles` runs
  **two daemon threads** (`SerialWorker`s): `localfiles`, which does a click's PREPARE and LAUNCH,
  the contexts they are made under and the exit cleanup, and `localfiles-facts`, which does the
  looks that a reply's links ask for. The seam is `gate.LocalReading` and `gate._local_paths`
  (reader), `views.follow_local_links` and `views._local_followed` (click and hover), and the
  app's `_link_context`, `_read_local_links` and `_draw_link_prompt`. `links._spawn` gained one
  check.
- **Two premises in the task brief that the tree contradicts.** It says main is `e5a7bb8` with #88
  merged. This checkout's `main` and `origin/main` (a local directory, `~/Source/pptmstr`)
  are both `f4cbb4c`, and `git cat-file -t e5a7bb8` says it is not an object here [ran]. This is
  reported to the coordinator; nothing below depends on it. Its other premise, that the refusal of
  `file:`, bare paths and application schemes is deliberate and is the problem to solve, is
  confirmed by `links.py`'s docstring [read].

### What `xdg-open` does with a path

All [read] from `/usr/bin/xdg-open` 1.1.3 unless marked [ran]:

- On KDE it runs `kde-open5 "$1"`, on GNOME `gio open "$1"`; they type the file with their own
  readers of the shared MIME database and run what is associated. This machine is KDE.
- In generic mode `open_generic` strips a `file:///` URI to a path (it percent-decodes it and
  drops a `#fragment` and a `?query`), types it with `xdg-mime query filetype`, then falls through
  `run-mailcap`, `mimeopen`, and finally `open_envvar`, which **runs each of `$BROWSER` or a list of
  browsers with the file as its argument**.
- `xdg-mime` types a file **by its name first**. [ran] on this machine, over files made for the
  purpose in `$TMPDIR` and since deleted:

  | file | what it is | `xdg-mime query filetype` | `file --mime-type` |
  |---|---|---|---|
  | `a.md` | a `#!/bin/sh` script | `text/markdown` | `text/x-shellscript` |
  | `b.md` | a `[Desktop Entry]` file | `text/markdown` | `text/plain` |
  | `d.txt` | a copy of `/bin/true` (ELF, mode 755) | `text/plain` | `application/x-pie-executable` |
  | `e.html` | a `[Desktop Entry]` file | `text/html` | not asked |
  | `g.md` | a symlink to `/bin/true` | `application/x-executable` | `inode/symlink` |

  So the extension we check and the type `xdg-open` dispatches on can differ in both directions,
  and a symlink changes the answer. What happens next, when a handler is given a file whose name
  lies about it (does `kde-open5` run an executable named `.txt`?), was **not run**: no handler was
  launched, on purpose [unverified].
- A path starting with `-` is read as an option by `xdg-open`. Every path pptmstr hands over is
  absolute, or a name pptmstr chose (§3.6).

---

## 1. What counts as a local-file link

**Decided: three forms, each with its own strictness, all gated by existence.**

### 1.1 The forms

| form | example | a link? |
|---|---|---|
| `file:` URI | `file:///home/w/x.md#L12` | yes, if its authority is empty or `localhost`, and it has no query |
| Markdown destination with no scheme | `[the guide](docs/guide.html)`, `[x](/abs/x.md:12)`, `[x](~/notes/x.md)` | yes, as the writer made it a link |
| Bare token in prose, or a code span that is only that token | `` `pptmstr/links.py:103` ``, `see tests/test_links.py` | yes **only if the file exists** (§1.3) |

Not a local-file link, and handled as today (refused by `links.followable` with its reason):
every other scheme; `~user`; `$HOME/x`; a glob; `//host/share`; a Windows path (`C:\x`: a
one-letter scheme); `file://host/x` (a non-local host: SMB or NFS on some systems, and nothing
the writer of a reply has a use for); a `file:` URI with a query (`xdg-open` drops it, so what
opens would differ from what is shown); a path with an empty name or only `/`.

### 1.2 How a destination is read

- **A destination is a local path before it is a scheme.** `README.md:12` and `links.py:103` match
  `links._SCHEME` (`links.py`, `_SCHEME`), which would make `links.py` a scheme and refuse it.
  So `localfiles.parse` runs first and claims: the `file:` scheme, and any destination that, with a
  trailing `:digits` or `:digits:digits` removed, has no `:` before its first `/` or `.`-extension.
  A destination it claims is **never** passed on to `links.follow` and so never reaches a launcher as
  a URI. `javascript:12` is therefore read as a file named `javascript`, line 12, which is harmless;
  `javascript:alert(1)` is not claimed and is refused as before. A test pins both (§6).
- **Line and column.** `:12`, `:12:3`, `#L12`, `#L12-L20`, `#L12C3` and `#L12-20` are read; the
  rest of `#` is refused. `path:12` is what agents write today (`pptmstr/links.py:103`); `#L12` is
  what GitHub and the reader's own `normalizeLink` leave alone. A line is advisory: it is never
  part of the path. It is parsed and kept, but **a system handler ignores it** (§2.4): in this first
  build nothing uses it, and it is kept for the viewer that is the likely later step. A plain
  anchor (`#install`: one to 128 of `A-Za-z0-9_-`) names a heading in the document, which is the
  handler's business: it is dropped, the ref has no line and the file is opened. Any other
  fragment (a `%`, a `.`, a `/`, a second `#`, a space, more than 128 characters) is refused.
- **Percent-encoding.** A `file:` URI and a Markdown href are decoded **once**, because the
  reader's `normalizeLink` has already encoded a space as `%20` and a URI is encoded by
  definition (RFC 8089). The decoded text is then checked again for the characters
  `links.followable` refuses in the encoded form (`_REFUSED_CATEGORIES`: controls, format
  characters, separators, lone surrogates): `%0A` and `%E2%80%AE` (a bidi override) pass the encoded
  check and must fail the decoded one. A plain space (U+0020) is the one separator a real file name
  needs and the only one allowed. A NUL is refused. A second decode is never made (`%252e` stays
  `%2e`).
- **`~`.** `~/` is the operator's home. `~user` is refused: pptmstr cannot say whose it is without
  the password database, and a link a model writes has no use for it.
- **Length** is `links.MAX_LENGTH`, the same bound, for the same reason.

### 1.3 Existence is part of the grammar for bare tokens

A bare token is the weakest claim a writer makes: `and/or`, `I/O`, `km/h`, `v1.2`, `0.3.0`, `e.g.`
all look like paths. The 2026-10-20 record's rule for bare addresses was "a link the writer did not
mean costs more than an address left as text" (§2.4). Applied here: **a bare token is made a link only
when the existence cache says it is a regular file** under the session's base. Then the grammar can
be loose (a token with a `/`, or ending `.ext` with one to eight letters or digits, and optionally
`:line[:col]`, trimmed of trailing punctuation as `_bare_addresses` trims it), because a wrong guess
is not drawn as a link at all. **A run of more than `BARE_MAX` (1024) characters is never a
candidate**, even if trimming its trailing punctuation would bring it under the bound: the bound
is checked before the trim, and the trim counts brackets once, so it is linear in the run (a
test holds a run of a hundred thousand `)` under half a second). A code span that holds only such a token is read the same way, and the
link wraps the code run (markdown-it allows `code_inline` inside a link; `_show_destinations` already
reads both). Fences, indented code, tool output, prompts and notices are never linked, as now.

An explicit `[text](path)` is a link whether or not the file exists, because the writer made it one.
Its target is **marked** when it does not exist (§4).

### 1.4 How relative paths resolve

**Against the working directory of the session whose words the view holds: `AgentRecord.cwd`,
resolved (`tree.session_base`).** [judgement, from the tree:]

- In the transcript the markdown kinds are the session's own output and reasoning
  (`_MARKDOWN_KINDS`), so the session whose reply it is is the writer, and a relative path in it was
  written from that session's `cwd`. Its sub-agents inherit `cwd` (`model.py` line 2561). A
  sub-agent that `cd`s inside a Bash call does not move the CLI's `cwd`, and pptmstr cannot see a
  `cd`, so this can be wrong for a sub-agent that works elsewhere. The hover and the confirm
  modal say the resolved path (§3.5), which is the cheapest correction.
- **Not the process's directory** (pptmstr's own `cwd` is wherever it was started), and **not the
  reader's selection**: the same reply must resolve the same way whichever session is selected.
- **A view with no session context resolves no relative path.** An operator prompt, a peer's message
  shown in another session's transcript, a pptmstr notice, the settings sample text: none carries a
  base, and a relative path in one stays text or a refused link. An absolute path or a `file:` URI
  has no base and works anywhere a context is given (§3.3), and nowhere else (§5.3).
- **A file viewed in pptmstr** would give its own links a base of **its own directory**, because
  that is how a document names its neighbours, and the roots check (§3.3) would still bound it.
  There is no viewer in this first build, so this is not built; it is recorded for the later step.
- **A brief entry** (`brief_pane.py`) is not given a base in the first build: it is written by the
  operator or a lead for a session that reads it from its own `cwd`, and the entry is not that
  session's reply. Left to choice 7.

---

## 2. What a click does, per kind of file

### 2.1 How the kind is decided

**By our own reading of the bytes we opened, with the name as a hint and never as the answer.**
Three reasons, each from §0:

1. `xdg-open` decides by its own lookup, and the lookup is by name first, then by what the
   desktop's opener does. A decision made on the name we checked is not the decision made on the
   path we hand over.
2. A symlink changes `xdg-mime`'s answer (`g.md` above). We resolve first (§3.3) and look at the
   file we resolved to.
3. The content is the one thing a model cannot present as something else without it being the
   something else: a file that begins `%PDF-` is read as a PDF by a PDF viewer; a file that begins
   `\x7fELF` is never a document.

The kind comes from `classify(name, head)` (pure; `head` is the first 64 KiB read from the
descriptor). The name chooses the **candidate** from a table (§2.2); the head must **confirm** it.
A name with no candidate falls to "text if the head is valid UTF-8 without a NUL, else binary".
The last suffix counts (`x.md.exe` is `.exe`, which has no candidate), compared lower-cased.

### 2.2 The kinds and what a click does (defaults; choices 1, 3 and 6)

Every row ends in a hand-off or a refusal. There is no viewer in the first build, so nothing is
"shown in pptmstr", and a kind that is only text gets no special route.

| kind | candidate by name | confirmed by head | click does |
|---|---|---|---|
| Markdown | `.md`, `.markdown` | valid UTF-8, no NUL | **hand-off of the ORIGINAL** to the system handler (choice 1, decided), whoever wrote the link and wherever the file is (choice 4, decided); a COPY instead only with `TEXT_COPY_WHEN_UNATTENDED` on for an unattended session's link, or `REGION_COPY` on for a file in an unattended region, whoever wrote the link (§3.7) |
| Text, source, config, logs | a table of common suffixes and names (`Makefile`, `LICENSE`, `Dockerfile`), and **any** unlisted name | valid UTF-8, no NUL | as Markdown |
| HTML, XHTML | `.html`, `.htm`, `.xhtml` | decodes as text, and its first non-space byte after any BOM is `<` | **hand-off of the ORIGINAL, its scripts running,** after the confirm (choice 3, decided), for an unattended session's link and for a file in an unattended region too (choice 4, decided); the system must type it `text/html` or `application/xhtml+xml` (the type `xdg-mime` gives a `.xhtml` here; a copy is named `.html` and typed `text/html`); refused for an unattended session with `HTML_UNATTENDED` set to `REFUSED`, and a COPY with a CSP and scripts blocked for one with `SCRIPTS_BLOCKED_COPY` or `HTML_COPY_WHEN_UNATTENDED` on, and for a file in a region with `REGION_COPY` on (§3.7) |
| SVG | `.svg` | as HTML | **refused.** There is no viewer to show it as source, and an SVG can carry script |
| Image | `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp` | the format's signature | hand-off of a COPY (§2.3) |
| PDF | `.pdf` | begins `%PDF-` | hand-off of a COPY (§2.3) |
| Anything else | everything not above | not text | **refused**: the reason says what it looked like; "copy the path" is offered |
| Directory, FIFO, socket, device | | `fstat` is not a regular file | refused |

**Refused for any hand-off, original or copy, whatever the kind says** (`handoff_refusal`): an
execute bit on the file (`mode & 0o111`), a head beginning `#!`, a head that is a `[Desktop Entry]`
(after a BOM, whitespace, blank lines and `#` comment lines), and a kind outside the allow-list
above. A name is refused outright, even when the bytes are text, if it is `.desktop`, `.sh`,
`.command`, `.jar`, `.AppImage`, `.lnk`, `.url`, `.app`, `.docm`, `.deb` or similar: with no viewer,
nothing is "viewable as text" any more, so a script that is text has no safe route and is refused.

**An HTML copy is refused if the page redirects itself or can change its own decoding** (`page_refusal`).
It is asked of the copy route only: an original is not given a policy, its scripts run, and a
script can navigate and change a decoding as well as a meta element can. `handoff_refusal` takes
`page_policy`, on unless the caller says otherwise, and the shell turns it off at PREPARE and at
the LAUNCH on both routes: the copy's one page check is `page_refusal` over every byte at its
staging, which covers the head too.
Searched over every byte of the page, comments and strings included, because failing closed is
cheaper than parsing: an `http-equiv` of `refresh` in any case, spacing or quoting (and an
`http-equiv` value that begins a character reference, which a browser decodes, such as
`&#114;efresh`), and any ESC (0x1B) byte, which is how ISO-2022 switches character sets in the
middle of a token. A redirect matters because no policy stops a navigation: a page that refreshes
to its original leaves the copy on its own, with no click, and the original runs its scripts. An
ESC matters because a page that selects ISO-2022-JP can read the policy element that `with_csp`
inserts as other characters. The copy's staging applies it to every byte the copy is made of (§2.3), since a redirect can sit
after the first 64 KiB. With `HTML_ATTENDED` set back to the copy route these are what hold.

**Two consequences worth stating.** A `.md` that is a `#!/bin/sh` script (§0's `a.md`) or a
`[Desktop Entry]` (`b.md`) is refused by its head, though `xdg-mime` calls it `text/markdown`. And a
file whose name says `.md` and whose bytes are an ELF has a NUL, so it is "not text", and is
refused rather than handed over.

### 2.3 Hand-off, and its two modes

A hand-off is a launch of the system opener with one argument. Its mode is one of two:

- **ORIGINAL.** Text, source and Markdown (choice 1, decided), and HTML
  (choice 3, decided; §2.5), whoever wrote the link (choice 4, decided). The argument is the file's
  resolved absolute path, which pptmstr computed and re-checked (§3.8), never the model's text.
  It is the right mode for text because the operator may want to edit it, and an edit of a copy
  goes nowhere. Its cost is a race the handler leaves open, which is stated in §3.8 and not closed.
- **COPY.** Images and PDFs, and the fallback for text and for HTML described in §3.7. The
  worker **copies the bytes it already read** (from the descriptor, up to a cap) **into a directory
  pptmstr owns** and opens the copy:
  - The directory is `0700`, under the user's runtime or cache directory, made by pptmstr and
    checked to be ours and not a symlink each time. It is also checked to be **at its own
    path**: the descriptor it was opened by must say the path it was asked for, so a symlinked
    parent (`XDG_RUNTIME_DIR` on a symlinked mount, macOS's `/var`) refuses it, and nothing is
    written outside it. That fails closed (§8.2). The copy is `0600`, with **no execute bit**.
  - Its name is `<16 hex digits of the content's SHA-256>.<extension from our table>`. **No
    character of the model's path is in the argv**, so a leading `-`, a newline or a bidi override in
    the original name cannot be there (§3.6).
  - **An HTML copy begins with a UTF-8 byte order mark**, whether the page had one or not (it is
    not doubled), and then the policy meta (`with_csp`). A browser prefers a BOM to any
    `<meta charset>`, so the page cannot pick a decoding that reads the policy as something else.
    Staging searches every byte of the page with `page_refusal` first (§2.2).
  - **The copy's identity is taken from the descriptor it was written through**, `fstat` after the
    rename, and not by looking at the name: a file swapped in at the name between the rename and
    the look would otherwise be the identity recorded. LAUNCH holds the name to that identity.
  - The copy is removed at exit and when it is a day old.
  - A copy of text is read-only in effect: **edits go nowhere**, and the confirm modal says so.
  - The HTML copy, and `with_csp` and the staging check, are the route `HTML_ATTENDED =
    HtmlRoute.SCRIPTS_BLOCKED_COPY` takes (for an unattended session too, §3.7), and the one a page
    takes for an unattended session with `HTML_UNATTENDED = SCRIPTS_BLOCKED_COPY` or
    `HTML_COPY_WHEN_UNATTENDED = True`, or in a region with `REGION_COPY = True`. No default takes it.

Both modes run in two phases off the frame thread. **PREPARE** (on the click) places the path,
opens it, classifies, applies the refusals, asks `xdg-mime` for the type of **the exact path that
would be launched** (the copy, or the resolved original) and requires the answer to be in the set
the kind allows, and asks `xdg-mime query default` for the handler's desktop entry. **A type with
no registered handler is refused**: `xdg-open` would fall back to `run-mailcap`, `mimeopen`,
`$BROWSER` and a list of browsers (§0), none of which the modal can name. On a machine with no
`xdg-mime` (macOS) the query answers nothing, and the type check refuses "the file's type could not
be read": every PREPARE is refused there (§8.2). Its answer feeds the confirm modal (§3.5).
**LAUNCH** (when the operator confirms) is §3.8. A disagreement between `xdg-mime` and the kind is
refused with both answers in the reason: this is the guard against the mistyping in §0's table.

**The types a text file may be are an explicit list** (`_TEXT_TYPES`), and no other passes, fail
closed. It holds `text/plain`, Markdown, the data types config and logs come in (JSON, CSV, TSV,
YAML, TOML, INI) and a listed set of source and text types (Python, C and C++, Java, Rust, Go,
Lua, C#, Kotlin, Scala, Haskell, SQL, diff and patch, make and CMake, TeX, reST and AsciiDoc,
CSS, JavaScript and TypeScript, the readme family), under the names `/usr/share/mime` gives
and some it does not (kept for a database that has them). It is not a `text/x-*` wildcard,
because any package may register a handler that acts on such a type when it opens a file (a
registry importer for `text/x-ms-regedit`): that type, `text/x-msdos-batch`, `text/x-systemd-unit`
and every `text/x-*` not listed are refused, as are the shell-script, desktop-entry and executable
types. **Perl, Ruby and PHP are refused under every spelling, `application/x-perl`, `-ruby` and
`-php` and `text/x-perl`, `-ruby` and `-php`**: they are the types an interpreter registers for.
XML and HTML are not text (an XML file's handler is
often a browser, where XSLT and external entities run). Which of the listed names the database
confirms, and the listed names that remain a residual, are §8.2.

**Why a copy, where there is one.** The check and the open are two moments, and the file is the
model's to change between them. An autonomous session can run
`while true; do mv a b; mv c a; done` for the whole of its life: the window is milliseconds and the
attempt is free. A path check, however careful, leaves it. Handing over a file only pptmstr can
write closes it for content, mode, symlinks and names at once. What it costs: relative resources of
an HTML file do not load (§2.5), a very large file is capped (64 MiB, said when exceeded), and the
handler's "recent files" shows a copy. Decision 1 chose the original for text anyway, so the race is
accepted there, narrowed (§3.8), and the copy is kept where the writer is least trusted (§3.7).

### 2.4 The line

`path:line` is parsed and kept, and **a handler in this first build ignores it**: a PDF viewer's page
number is not a line, an HTML anchor is the page's business, and the system handler for `.md` is
asked to open a file, not a position in it. It is honoured only where pptmstr renders the file,
which is the viewer that does not exist yet. There is no editor action (choice 6).

### 2.5 Local HTML

An HTML file opened in a browser runs its scripts, may load other `file:` resources, and may fetch
the network. **A click on a page opens the original, its scripts running**
(choice 3, decided, §7.3): the confirm says "opens the original; its scripts will run in your
browser, with your network". How far a script can read other local files differs by browser and version, and was
not checked here [unverified]; what is certain from the page's own point of view is that it runs
code the model wrote with the operator's browser profile and network. What holds whichever route:
nothing is opened in a browser without the confirm (§3.5), which says of a page "opens the original;
its scripts will run in your browser, with your network", or, for a copy, "scripts blocked in this
copy; links in the page can still open other pages" (a click on a link in the page navigates,
which no policy stops). A page that redirects itself or holds an ESC byte is refused only on the
copy route (§2.2). A page from an unattended session, or in an unattended region, is the same: the
original, scripts running (choice 4, "Same as attended"). With the narrower constants on (§3.7) the
session's page is refused or is the copy with scripts blocked (`HTML_UNATTENDED`,
`HTML_COPY_WHEN_UNATTENDED`), and a page in a region is that copy whoever wrote the link
(`REGION_COPY`): the original there is the model's to swap. The modal adds "in a folder an
autonomous session can write" to any file in a region, whichever route it takes.
What a PDF viewer does with a PDF's active content (JavaScript, launch actions, embedded files)
is left to the viewer and is unmeasured (§8.2).

---

## 3. Safety model

### 3.1 Never execute

The invariant, in one sentence: **no argv pptmstr starts contains text a model wrote. A COPY
hand-off puts our own name in it, and an ORIGINAL hand-off puts OUR resolved absolute path in it,
computed by us, re-checked after the operator confirmed, and checked for refused characters
(§3.6).** There is no exception: the editor action of the first draft is gone (choice 6). Everything
else follows from it:

- Reading is `os.read` on a descriptor, and starts nothing.
- A COPY hand-off argv is `[opener, <our directory>/<hex>.<ext>]`. An ORIGINAL hand-off argv is
  `[opener, <resolved absolute path>]`. Neither is a `file:` URI.
- `localfiles` never calls `links.follow`, and `links.followable` is not widened: it keeps refusing
  `file:` and a scheme-less destination, which is the backstop if the claim in §1.2 ever has a hole.
- No `chmod +x`, no `Popen` with a model path as `args[0]`, no `shell=True`, no `os.startfile`,
  no `open -a`. The same `_spawn` is used, so DEVNULL streams, a new session and the reaper
  thread are the ones the 2026-10-20 record argued for.

What `xdg-open` and `open` can run for a file is the reason hand-off is an allow-list and not
a deny-list (§3.2): an executable by mode, a shebang file, `.desktop`, `.AppImage`, `.jar`, `.run`,
`.command`, `.app` bundles, `.lnk`, `.url`, `.deb`/`.rpm` (an installer), `.docm`/`.xlsm` (macros),
`.hta`, `.chm`, `.jnlp`. A shebang file named `.html`, an ELF named `.txt` (made above), and a
`.md` that is a `[Desktop Entry]` all type as harmless names. Whether a given handler then runs them
was not run here [unverified]. For an ORIGINAL the design cannot rely on the answer alone, and so
refuses by mode, head and `xdg-mime`'s type of the exact path (§3.8), and states what it still
leaves.

### 3.2 Allow-list, not deny-list (decided)

**Allow-list by kind, fail-closed.** The argument is decisive from the safety side alone:

- The set of things a handler will run is open-ended and per user. A package installs a new
  `.desktop` handler or a new MIME type and the set grows; a deny-list is a list of the things that
  were known when it was written.
- A deny-list is checked on the name, and §0's table shows the name does not decide the type.
- The cost of an allow-list is a refused harmless type, which costs a click and shows a reason.
  The cost of a deny-list's miss is a program started by a model's link.
- The allow-list is the kinds of §2.2: text, source and Markdown; HTML (by choice 3); images; PDF.
  With no viewer, text is a hand-off kind too, so the list is no longer short for being a viewer's
  complement, and its names are refused even when the bytes are text (§2.2). That raises the cost
  of the allow-list (a harmless `.sh` is refused, with a reason); it does not weaken the argument,
  because the cost of a miss grew with it.

### 3.3 Where links may point (choice 2)

Whichever roots are chosen, the check is the same and is made **on the resolved path of the
descriptor we opened**:

1. Join the written path to the base (relative) or take it (absolute, `~/`). A relative path with no
   base is refused. **Then collapse the joined path as text** (`.` and `..` folded, no symlink
   read) **and require it to lie under a root, in its written spelling or its resolved one. A path
   that does not is refused as "outside every root", and the resolver is not asked about it.**
   Resolving is an `lstat` of every component, and a path under an automounted `/net`, an AFS cell
   or a dead `sshfs` is a lookup on a host the model chose, made by merely displaying a reply
   (every bare token of every reply is looked at, §4.2). This is a prefilter and only that; it
   never allows anything: step 3 is still asked of the resolved path. Two consequences, both
   fail closed: a link **written through a symlink that lies outside every root is refused without
   a lookup, even when the symlink points into a root** (`/home/op/shortcut/a.md` where
   `shortcut` leads to `/work/proj`: write the path the operator sees under the root); and the
   collapse is textual, so `a/../b` where `a` is a symlink is judged first as `b`, and then, if
   that passes, resolved physically.
2. Resolve it with the shell's `resolve(path, roots)`, which gives the answer `tree.placed`
   gives (a test holds them equal over ten shapes of path) and reports a loop as unplaceable
   (more than 40 symlinks, the kernel's own bound). That is the answer for `..` too: `a/..`
   is resolved **physically**, after `a`'s symlinks, as the kernel will, not folded lexically.
   **It is bounded by the roots**: it walks one component at a time with `lstat` and `readlink`
   and, as soon as the prefix it has reached is neither inside some root nor an ancestor of
   one, answers None with no further `lstat`. A symlink inside a root that points at
   `/net/host` therefore costs one `readlink` and nothing under `/net`. The core cannot tell a
   loop, a path that leaves every root through a symlink and a path that cannot be placed apart
   (the resolver answers None for each), so its reason names all three: "the path loops, leaves
   every root through a symlink, or cannot be placed". A component that does not exist ends the
   lookup and the rest is taken as written, as `tree.placed` does, so a file not yet written is
   still placed (and then reported missing).
3. Require the result to be under a root, compared as path **components** on both sides resolved
   (`is_relative_to`, as `tree.py` does: `/work/proj-evil` is not under `/work/proj`). A root that is
   itself a symlink is resolved first.
4. Refuse the credential paths (`DENIED_CREDENTIAL_FILES` expanded, `denied_records()`,
   `denied_channels()`) **even inside a root**: a root that happens to contain `~/.ssh` (a project
   kept under a directory that holds it, or a wider choice later, §3.4) must not make
   `~/.ssh/id_ed25519` one click away on a screen that may be shared. This is the second fence, not
   the first: under B the roots decide, and this list catches what a root holds by accident.
   `/proc`, `/sys` and `/dev` are under no root by construction.
5. Open the resolved path with `O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC`. `O_NONBLOCK`
   so a FIFO is not waited on; `O_NOFOLLOW` so a final component swapped to a symlink after step 2 fails.
6. `fstat` the descriptor: it must be a regular file (`S_ISREG`). A device, FIFO, socket or directory
   is refused here, on what was opened, not on what was named.
7. **Ask the descriptor where it is** (`/proc/self/fd/N` on Linux, `fcntl F_GETPATH` on macOS)
   and repeat step 3 on that. This closes the one thing `O_NOFOLLOW` does not: a *parent*
   component swapped to a symlink between steps 2 and 5. It is the substitute for `openat2` with
   `RESOLVE_BENEATH`, which Python does not expose. [The shell's tests open real files in a
   temporary tree through the default `Ports.fd_path`, the `/proc/self/fd` readlink on Linux
   [read in the tests, not re-run by this record's editor]; `F_GETPATH` on macOS was **not run**.]
8. Read at most a cap (64 KiB of head to classify, 64 MiB to copy), whatever `st_size` says: a file
   that grows, or a `/proc` entry that reports 0, cannot make the read unbounded.

The pure predicates for step 3, `under_roots`, and for the unattended regions of §3.7,
`in_unattended_region`, are exposed by the core, so the shell's descriptor re-check and the policy
share one rule.

TOCTOU is therefore closed for **what is handed over as a COPY** (a copy of the bytes read from the
one descriptor, §2.3). It is **not closed for an ORIGINAL**: the handler opens a path by name some
time after our check. That is narrowed in steps and stated in §3.8, and it is the price of
decision 1.

### 3.4 What each place gets: roots (choice 2, delegated to the lead; the lead chose B)

The roots are a function of the session the link came from, never of the destination.

**Attribution.** The operator was asked and answered, verbatim: "Tell the lead to self evaluate
these." (the operator, in the coordinator session's conversation, 2026-12-23, relayed by the
coordinator in c-591a78451484 [relayed]). The delegation covers this choice only: choices 3 and 4
were the operator's, and are answered (§7.3, §7.4). This choice is therefore **delegated to the lead; the lead chose B**,
not the operator, and §7.2 gives the reasoning.

| option | roots | what it changes |
|---|---|---|
| A | the session's `cwd` (resolved) only | safest; the operator's own example (an HTML guide in another session's worktree, `~/.pptmstr/worktrees/...`) is refused |
| **B (chosen)** | A, plus the resolved `cwd` of every session in this fleet (`snap`'s records), pptmstr's worktrees directory, the briefs directory, and `Settings.extra_link_roots`; minus the guard below | covers `path:line` citations, the guides and briefs in sibling worktrees, and nothing else; a link cannot reach a place no session of the operator's works in |
| C | everything under `$HOME`, minus §3.3 step 4 | one click to any of the operator's files; the credential list is the only fence |
| D | anywhere readable, minus step 4 | a reply can put `/etc/shadow`'s readable neighbours one confirm away |

For an ATTENDED session's link (`STRICT`, `PERMISSIVE`) the roots are exactly:

- the writing session's resolved `cwd`;
- the resolved `cwd` of every session in the fleet;
- pptmstr's worktrees directory;
- the briefs directory;
- `Settings.extra_link_roots`.

Credential paths are refused inside any of them (§3.3 step 4). `/proc`, `/sys` and `/dev` are under
none. **An unattended session's roots are these same roots** (choice 4, decided "Same as attended",
§7.4). The narrower set, its own `cwd` and the briefs directory, is still computed, and
`localfiles.UNATTENDED_ROOTS_NARROWER = True` makes `roots_for` give it (§3.7).

**The guard.** A `cwd` that is `/`, the user's home, or an ancestor of the home is **not admitted
as a root**, whether for its own links or for any other session's. An `extra_link_roots` entry that
is `/` or the home is refused with a log line, and never reaches the roots. This is the one way B
silently becomes C or D (one session started in `~` would turn B into C for every session), so it
is stated as a rule, with tests (§6.2). Widening to the whole home stays possible as the operator's
explicit choice of a subdirectory, never by accident. The cost of the guard: a session started in
`~` or `/` has no root of its own, so its relative links are refused unless the target lies under
another root, with a reason that says the `cwd` is too wide. The guard is applied to the unattended
set of §3.7 too, so a wide `cwd` is no root there either. The context keeps the resolution the
guard checked: `make_context(..., guarded=True)` takes the roots and regions as given and does not
ask the resolver about them again, so a root swapped to a symlink to `/` between the guard and the
context cannot become a root. **The guard is narrow, and says so**:
it covers `/`, the home and its ancestors, and nothing else. A session started in `~/.config`,
`~/.local`, `/tmp` or `/etc` makes that directory a root for the whole fleet; the credential list
(§3.3 step 4) is then the only fence between a reply and the tokens under it that are not on
that list. That is the reason to revisit this choice (§7.2, §8.2).

**One function computes the set.** `localfiles_shell.roots_for(record, fleet, settings)` returns the
roots, the guard included, and feeds `LinkContext.roots` (§6.1). The core only reads
`context.roots`; it holds no list of its own and does not know there is a fleet.

The operator-added list is a setting (`Settings.extra_link_roots`, a tuple of real paths) in the
shape the folder-trust record chose for `trusted_folders`: kept in `settings.json`, which every write
tool refuses (`gate.reach.settings_written`; the folder-trust record's claim, and the function is
there [read], its coverage of every tool was not re-checked), so no session can add a root for itself. It is a new
field, not a reuse, since `trusted_folders` is not built here. **A settings field is new behaviour,
of a small kind, and it is part of B's reversibility** (§7.2): widening is a settings edit and not
code.

### 3.5 Showing the resolved path before anything opens

- **A hover shows it.** The tooltip says `written -> resolved`, or "not opened: <why>" (outside
  the roots, not there, not a regular file), from the facts cache (§4); while the worker has not
  answered it says "checking...". It is never computed on the frame thread
  (`LocalFiles.hover`: memory and a queue). Anything a file system made, a resolved path
  included, is drawn through `shown`, which writes a newline, a bidi override or a lone surrogate
  as `\u{XXXX}`, so a symlink target cannot move or hide what the operator reads.
- **Every hand-off asks first** (choice 5, settled by the session): a modal
  (`app._draw_link_prompt`) in the pattern of `_draw_not_done` (it waits for any other modal)
  with the resolved path, the destination as written, the kind, the size, the type `xdg-mime`
  reports for the path to be launched, "opened by" the handler's desktop entry from `xdg-mime
  query default`, the mode (the original, or a read-only copy where "edits go nowhere", with the
  copy's path), "opens the original; its scripts will run in your browser, with your network", or
  "scripts blocked in this copy; links in the page can still open other pages", for HTML, and "from a session nobody was watching" for an unattended one;
  and Open, Copy path, Cancel (`localfiles_shell.confirm_lines` makes the lines). The entry name
  is said because the operator is the one who knows what that handler is. The facts come from
  PREPARE (§2.3). Open starts LAUNCH (§3.8).
- **Only a mouse click on Open opens the file.** Enter, Keypad Enter and Space do not, and
  neither does the click that raised the modal nor the second click of a double-click that lands
  where Open appears. The window takes no navigation input (`no_nav_inputs`; the flag on Open
  alone was not enough in the test), default focus is on Cancel, and Open is disabled until half
  a second after the modal is first drawn and a frame has been drawn with the mouse up after
  that. The tests that show it set `nav_enable_keyboard` on the ImGui context, which is what
  hello_imgui is believed to do; **whether the app's own context has it is unmeasured, and
  nobody has seen the modal in a real window** (§8.2).
- **There is no View action in the first build.** The gate keeps a place for one (its `Action` can
  gain a variant without reworking the dispatch of §5.2), and the modal has room for a second
  button beside Open.

### 3.6 The argv

`[xdg-open, <path>]`, or `[open, ...]` on macOS, with exactly one argument and no shell.

- **A COPY:** the path is ours, absolute, a hex name and a suffix from the table, so it contains no
  `-` first, no newline, no space and nothing a model wrote.
- **An ORIGINAL:** the path is the resolved absolute path of the descriptor we opened. It descends
  from the model's text and from names in the file system, so it can hold what the written text
  did not: a symlink target can hold a newline though the link read clean. `launch_path_refusal`
  therefore requires the **resolved** path to be absolute, not to start with `-`, and to contain no
  character of `links`' refused categories (a space, U+0020, is allowed: it is one argument).
- `_spawn`'s `startswith("-")` guard stays and gains `os.path.isabs` for a non-URI argument.
- A `file:` URI is **never** what is handed over: `xdg-open` re-decodes it (§0), a second reading of
  text we already read once.

### 3.7 Attended and unattended sessions (choice 4)

A click is always the operator's act, in both. What could differ is **how much the writer was
watched**: an unattended session's reply, its link and its files were produced with nobody reading
its tool calls, possibly steered by text it read, and it can write anywhere in its `cwd` (the
autonomous write region). **The operator decided, 2026-12-30 (§7.4, "Same as attended"), that the
writer's rung does not differ; the place rule, `REGION_COPY`, is the coordinator's settlement of
the same answer (§7.4).** What the table holds is the rule as it stands, with the narrower treatment each
row had before that answer, still in the code and reached by the constants it names. Two things
can narrow a click, and each has its own constants: **who wrote the link** (an unattended session:
`HTML_UNATTENDED`, `HTML_COPY_WHEN_UNATTENDED`, `TEXT_COPY_WHEN_UNATTENDED`,
`UNATTENDED_ROOTS_NARROWER`) and **where the file lies** (a directory an autonomous session can
write: `REGION_COPY` alone, whoever wrote the link, an attended writer included). The reason for
the split is the one the next paragraphs give: the race belongs to the writer of the directory,
not of the reply, so the place is not the link's writer's to set.

| | attended (`STRICT`, `PERMISSIVE`) | unattended (`AUTONOMOUS`), as it stands | unattended, narrower: the constant that turns it on |
|---|---|---|---|
| roots | the set in §3.4 (B, guard included) | the same set | its own `cwd` and the briefs directory only (the guard of §3.4 applies): `UNATTENDED_ROOTS_NARROWER = True` |
| text, source, Markdown | ORIGINAL after the confirm | ORIGINAL after the confirm, in a directory an autonomous session writes as well | a read-only COPY: `TEXT_COPY_WHEN_UNATTENDED = True`; and for a path in an unattended region, whoever wrote the link: `REGION_COPY = True` |
| images, PDF | COPY after the confirm | COPY after the confirm | no difference |
| HTML | ORIGINAL, scripts running, after the confirm (choice 3, decided) | ORIGINAL, scripts running, after the confirm, in an unattended region as well | refused: `HTML_UNATTENDED = HtmlRoute.REFUSED`; or the copy with CSP and scripts blocked: `HTML_UNATTENDED = SCRIPTS_BLOCKED_COPY` or `HTML_COPY_WHEN_UNATTENDED = True`; and for a page in an unattended region from any session `REGION_COPY = True` |
| SVG | refused | refused | refused |

**No setting makes an unattended context more permissive than an attended one.** The routes are
ordered `REFUSED` < `SCRIPTS_BLOCKED_COPY` < `ORIGINAL_WITH_SCRIPTS`, and an unattended session's
page takes the **less** permissive of `HTML_ATTENDED` and `HTML_UNATTENDED`: `HTML_ATTENDED` set
to the copy gives an unattended session the copy too, with `HTML_UNATTENDED` left at the original;
`HTML_UNATTENDED` can only narrow what `HTML_ATTENDED` gives. Text is a copy for an unattended
session whenever it would be for an attended one, since `TEXT_COPY_WHEN_UNATTENDED` and
`HTML_COPY_WHEN_UNATTENDED` add to `REGION_COPY` and never take away from it. What reverts what:
`HTML_ATTENDED = SCRIPTS_BLOCKED_COPY` is the copy for every session (decision 3 reverted, and
with it decision 4's page); the rest of decision 4 is the other constants, each its own.

Only `policy is AUTONOMOUS` is known at render time (§0). A session "with no operator attached"
(`interactive` false) is not told apart on the record; it is treated as attended, which is the
less strict side (§8.2). That is a gap in what the store holds, and closing it is a small addition to
`AgentRecord` that this feature should not make silently. A recalled session is treated by `granted_policy()`, and one that says
nothing (None) as unattended: nothing says it was watched.

**A session is judged by the least-watched rung it has run under, not only the rung it runs at.**
A session's words and files are made under the rung it runs at the time, and a record carries
only the rung it has now, with no field for the one before. So that the brake (the operator
moves an AUTONOMOUS session to STRICT with `_restart_as`) does not raise the trust of what it
wrote while nobody watched, the app keeps one fact per session id outside `AgentRecord`:
`localfiles_shell.Rungs`, held as `AppState.link_rungs`, with the sessions that have run
`AUTONOMOUS` or under no rung anyone knew (`unattended`) and those that have run `AUTONOMOUS`
(`autonomous`). It is added to from the snapshot every frame (`_read_local_links`) and when a
restart moves an AUTONOMOUS session off the rung (`_restart_locked`), and never forgotten while
the process runs. `inputs_for` makes such a session's links unattended and its `cwd` an unattended
region once it has run AUTONOMOUS. **With the defaults that changes nothing a click does** (§7.4):
the flag is carried, drawn in the modal as "from a session nobody was watching", and read by the
narrower constants; that is why `Rungs` is kept as it is. With them on, the roots narrow, HTML is
refused or the blocked copy and text is a COPY; with `REGION_COPY` on, other sessions' links into
the region are COPIES too. The transcript survives the restart
(`_carried_transcript`), which is why its earlier words are still on screen to be judged. **What
`Rungs` cannot know** is a rung from before this process: a session recalled from a session file
that says STRICT, after an AUTONOMOUS run in an earlier process, is treated as attended (§8.2).

**An unattended region** is a resolved directory an AUTONOMOUS session can write: the `cwd` of
every session that runs AUTONOMOUS or has run so in this process. The context carries them (`unattended_regions`) and the core answers
`in_unattended_region(resolved, context)`. **There is no fallback by region** (§7.4): a text file or
a page in one is the original, whoever wrote the link. The narrower rule is one parameter,
`REGION_COPY`, off, and it alone decides the place: on, a text hand-off is a COPY and a page is the
scripts-blocked copy when the resolved path lies in an unattended region, whoever wrote the link,
an attended writer included. The writer constants (`TEXT_COPY_WHEN_UNATTENDED`,
`HTML_COPY_WHEN_UNATTENDED`) do not read the region. The reason for it is §3.8's: the race belongs to the writer of the directory, not
to the writer of the reply. The cost of leaving it off is the one §7.4 states and §8.2 keeps. The
confirm modal names the place whatever the constants say: a file in a region gets the line "in a
folder an autonomous session can write: the file could be swapped before it opens", on either
route, so the operator sees the swap risk when the default hands over the original.

### 3.8 The risk that remains for an ORIGINAL hand-off, and how it is narrowed

An ORIGINAL is opened by the handler **by name**, after pptmstr started it. Between our last check
and the handler's `open(2)` there is a window, and whoever can write the file's directory can use it.
The mitigations, in the order a click meets them:

1. **PREPARE, then LAUNCH.** PREPARE runs on the click and shows the modal. LAUNCH runs when the
   operator confirms, and **redoes** open, `fstat`, the descriptor's own path, `under_roots`,
   classify and every refusal on the file as it is then.
2. **An identity check.** The `st_dev`, `st_ino`, `st_mode`, `st_size`, `st_mtime_ns` and
   `st_ctime_ns` of the descriptor at LAUNCH must equal what the modal showed. The change time is
   in it because the modification time can be set back with `utime` and the change time cannot,
   and any write or `chmod` moves it. A file replaced, or edited, between the modal and the
   confirm is refused with a reason that names what changed. The descriptor must also be at the
   very path it was shown at (`expected`), not only under a root.
3. **The refusals of §2.2, applied to the file as it is at LAUNCH:** an execute bit, a `#!` head, a
   `[Desktop Entry]` head, a refused suffix, a kind outside the allow-list, and a type from
   `xdg-mime` for the **exact path launched** outside the kind's allow-list (`mime_refusal`; it fails
   closed on an unknown type).
4. **The resolved path re-checked** for refused characters (§3.6).
5. **The path is opened again after the `xdg-mime` query and the identity compared once more**
   (`_unchanged_since_asked`). The query takes tens of milliseconds, and a file swapped while it
   ran had passed every check before it. The path is opened again, and not only `fstat`ed on the
   first descriptor, since that descriptor keeps the old file whatever the name is now. A swap
   made after this last open is the window below.

**What is left, stated plainly.** After step 5 the handler opens the path by name. That is from
milliseconds to seconds later, and in that window whoever can write that directory can swap the file
for another, **including a symlink to an executable**. The §0 table showed that a symlink changes
`xdg-mime`'s answer (`g.md` types as `application/x-executable`), so the type we asked for is not
the type of what the handler may meet. Whether KDE's `kde-open5` or GNOME's `gio open` then **runs**
it was not measured here: no handler was launched [unverified]. The steps above shrink the window's
usefulness (the file must pass the same refusals twice and keep its identity across two opens),
not the window. Only a COPY closes it, which is why a COPY is the fallback where the directory's writer is least
trusted (§3.7, choice 4). An original in an attended session, in a directory no autonomous session
writes, is a click the operator confirmed on a path they were shown, and the remaining attacker is
whatever else the operator's account runs. **An HTML original is in the same window** (choice 3,
decided): the browser opens the path by name after step 5, and what it then runs is the page's
scripts, so a swap there is a swap to a page the operator did not see.

**A COPY is safe from the writer of the original, not from another process of the same user.** The
copies folder is `0700` and ours, and not hidden from the operator's own account. LAUNCH holds the
copy to the identity of the descriptor it was written through, its mode and its owner; it does not
re-hash the content, and it does not close the instant between the rename and the `fstat` of the
still-open descriptor. Who can use that, by the reviewer's reading of the gate [relayed, not re-traced here]: no session
silently (a STRICT or PERMISSIVE write waits for approval; an AUTONOMOUS session's Bash writes
are bounded by the sandbox to its `cwd`; the write tools are gated), so a process already running as the operator, outside any sandbox, with
write approval, and that process already owns the account. It is stated as a residual (§8.2) and
not as closed.

---

## 4. How links render, and where the existence check runs

### 4.1 What the pane shows

- A local link is drawn as every link is: the link ink, the hand cursor. The text is what the writer
  wrote. For a Markdown link whose text is not its destination, `_show_destinations` appends the
  destination as it does now.
- **A missing target is marked in the text:** the link's destination note gains `, not found`
  (`(docs/guide.html, not found)`), inside the link so it takes the ink. It is not a different
  colour, because imscribe has none per link (§0). The tooltip says the same and what was tried.
- **A bare token whose file does not exist is not a link** (§1.3): there is nothing to mark, and
  nothing is drawn that looks clickable and is not.
- A refused target (outside the roots, a credential path, an unknown kind) is a link whose tooltip
  says "not opened: <reason>", as a refused address does today (§2.6 of the 2026-10-20 record).

### 4.2 Where the check runs

**Never on the frame thread.** The rules for the three places a frame touches this:

1. **`refusal(destination)` for the tooltip** is called per hovered frame (`_say_a_refusal`). It reads
   an in-memory map (`peek`) and, on a miss, **queues a request and answers "checking"**. It calls
   no `os.*`. (`links.followable` stays as it is, and stays pure.)
2. **The reader rule** (`_local_paths`, a core rule next to `_bare_addresses`, run before
   `_show_destinations`) is the one that needs facts at parse time. It reads the same map and
   **queues** what it does not know, in a `wanted` set kept on the view's entry. It runs inside
   `gate.read`, on the frame thread, so it is `peek` and nothing else. Its context (base, roots, kind
   of session) is a `contextvars.ContextVar` (`gate._READING`) set inside `gate.read` when a
   `gate.LocalReading` is given (`views._reading` makes it), and reset in a `finally`: the parser cannot be handed it as an argument (§0), and a `ContextVar` is scoped to the
   call, where a bare module global would make the tests order-dependent (`gate/policy.py`, the
   `Policy` docstring, makes the same argument against module state). The alternative is an upstream change to imscribe to pass `env`; it is
   a better design and is not ours to make.
3. **A click** calls the handler, which **submits one job** (PREPARE, §2.3) to the worker and
   returns. When the operator confirms the modal, the frame submits **one more job** (LAUNCH,
   §3.8) and returns. Each outcome comes back on a queue the frame drains, as the bridge's results
   do (`bridge.submit`'s docstring: "results come back as intents"; here it is UI state, not a
   store intent).

**Two daemon threads**, each a `SerialWorker` (whose `settle` must be total), so that a click is
never queued behind a reply's hundreds of paths, and a path that hangs a look (a dead mount under
a root) stalls the facts and not the click:

- `localfiles` (`LocalFiles._worker`) does PREPARE, LAUNCH, the making of a session's context
  (`LocalFiles.context`: the roots are resolved on the disk, so the first asking queues the job and
  answers None, and a later frame has the answer) and the exit cleanup of the copies.
- `localfiles-facts` (`LocalFiles._looker`) does the looks a reply's links ask for: exists and is a
  regular file or not, the resolved path, the root it is under. It does **no reading of content**;
  content is read only for a click (PREPARE) and again for a confirm (LAUNCH).

`close` queues the cleanup on `localfiles`, waits for it for at most `serialworker.CLOSE_TIMEOUT`,
and gives `localfiles-facts` up without waiting, so a look held by a dead mount cannot hold the
exit. Nothing on the frame thread but `peek`, `request`, `click`, `confirm`, `drain`, `hover`,
`context`, `new_sweep` and `confirm_lines` is called, and each is memory and a queue.

### 4.3 The cache and its invalidation

- Keyed by `(LinkContext, written destination)`; the answer is `Fact(state, resolved, root,
  reason, checked_at)`, with the state one of a file, not there, not a regular file, and not opened.
- A positive answer is kept for the run and dropped when a click on it fails.
- **A negative answer expires after 10 seconds** (`NEGATIVE_TTL`), because the commonest miss is
  "I wrote report.html" said before the file is on disk. A view with a negative answer on screen
  re-asks when it expires.
- **At most 64 new requests per frame** (`SWEEP_LIMIT`): the app starts a sweep once a frame
  (`LocalFiles.new_sweep`, from `_read_local_links`), and a view reading never starts one, so
  the bound holds whatever number of views read in the frame; what is left over is asked next
  frame. At most 512 entries (`FACTS_MAX`), the one **put** longest ago out: a look from the
  frame (`get`) moves nothing, since an order made by looking would keep what is drawn and push
  out what is not.
- **The version moves only for news.** A changed answer, or a first answer that says a file is
  there or is not, moves it. An answer pushed out to make room, a first answer that says only
  "not opened" or "not a regular file", and an answer that expired change nothing, so more than
  512 paths in the views do not make every view read again every frame.
- **A new answer that differs from what a view was read with re-reads that view**, as a fence left
  plain is lexed again on a later frame: `_Entry.pending` is that mechanism for another cause. The
  entry keeps the set it `wanted` and the facts version it read with; a frame that finds either
  changed marks the entry for a re-read (`views._facts_changed`) and nothing else. **An answer
  that is gone is not an answer that changed**: a destination with none is asked for at once only
  if it was read as "not that", and otherwise when the five-second timer (`_FACTS_EVERY`) is due,
  which is what lets an expired "not there" find the file that has appeared since. Cost: one
  re-read of that view, only when a link on it changed state.
- **A stream does not make bare-token links** while it is open: the library reads a stream inside
  its own calls, where the context cannot be set, and a half-streamed `pptmstr/lin` would be a
  stat for nothing. They appear when the run closes into a settled document. Explicit `[x](path)` links
  in a stream still follow on a click and are marked by the tooltip only.

---

## 5. Where the policy lives, and where the context comes from

### 5.1 Context travels with the view, not with the process

`follow_links` stays one process-wide installer, for the global default. Local links need a context
per view, so a view's caller passes one:

```python
typeset.document(views, key, parts, links=LinkContext(base=cwd, roots=roots, unattended=False))
```

(Besides `base`, `roots` and `unattended`, the context carries the home directory, the denied
credential paths as resolved strings, `unattended_roots`, `unattended_regions`: the resolved
directories an AUTONOMOUS session can write, which are every autonomous session's `cwd`, §3.7,
and `written_roots` and `written_unattended_roots`: the same roots as written, collapsed
lexically, which is the spelling a link through a symlinked root starts with (§3.3 step 1).)

A context is built from a session's inputs by `make_context`, on the worker. The frame holds only
the inputs: `localfiles_shell.inputs_for(record, snap, settings, rungs)` reads text off the
snapshot (no filesystem call) and the app compares it each frame; `LocalFiles.context(inputs)`
answers None while the worker makes the context and the same context afterwards, so what the facts
hold for it is kept across frames. The transcript pane is handed `link_context`, a callable from
a record to its context (`app._link_context`), and draws every markdown view of the record's
output and reasoning with it.

`LinkContext` is a frozen dataclass held on `_Entry`. `_show_view` builds the `_Followed` for that view from the
global handler and its context, so a click and a hover both know which session they came from.
**No context, no local links**: a view that is not handed one behaves exactly as today, with every
local destination refused by `links.followable`. This makes the change opt-in per call site, and
the first build gives the context to the transcript pane only (choice 7), where `record` is at hand
(`transcript_pane.draw`, line 1742).

### 5.2 The dispatch

```mermaid
flowchart TD
  A[click or hover on a destination] --> B{view has a LinkContext?}
  B -- no --> L[links.follow / links.followable, unchanged]
  B -- yes --> C{localfiles.parse claims it?}
  C -- no --> L
  C -- yes, refused --> R[reason in tooltip or one line]
  C -- yes --> D[worker PREPARE: place, open fd, read head, classify, refusals, xdg-mime type, handler]
  D --> E{decide}
  E -- refuse --> R
  E -- hand-off, original or copy --> H[confirm modal: path, type, mode, handler]
  H -- cancel --> X[nothing starts]
  H -- confirm --> G[worker LAUNCH: redo the checks, identity must match]
  G -- changed or refused --> R
  G -- passes --> O[opener, one argument]
```

### 5.3 What is without a context

`localfiles.parse` claims only for a view that has a context, so an absolute path in a pane that
holds none (settings, the board, an operator's prompt) is today's refusal. A destination the
policy claims **never falls through to `links.follow`**: a claimed refusal is final.

---

## 6. Shape of the build and the tests

### 6.1 Modules

- **`pptmstr/localfiles.py`, the pure core.** No filesystem, no process, no clock, and no `os`
  import; the same contract as `links.followable`. Total: every function answers a `Refused` with a
  one-line reason where it does not like its input, and raises nothing.
  - `parse(destination) -> LocalRef | Refused | None` (None: not ours, so `links` takes it).
    `bare_ref(token)` and `bare_candidates(text)` (a `Bare` is a span and a `LocalRef`) read the
    bare tokens of prose, bounded by `BARE_MAX`.
  - `LinkContext` (frozen: base, roots, unattended, `unattended_roots`, denied credential paths,
    `unattended_regions`, home, and the written spellings of the roots; `roots` is already computed
    and already guarded, and the core only reads it), built by `make_context(base, roots,
    realpath, ...)`; `Kind`, `Placed`, `Action = Handoff | Refused`. A `Handoff` carries a
    `Mode`, ORIGINAL or COPY. A View variant is not built; `Action` can gain one.
  - `place(ref, context, realpath, home) -> Placed | Refused`, with `realpath` injected, as
    `grant.py` injects it. Its type is `Realpath = Callable[[str, tuple[str, ...] | None], str |
    None]`, called `resolve(path, roots)`: the roots are those in force, in the context's spelling
    and as written, or None for no bound (what `make_context` asks for the operator's own paths).
    `place` collapses the joined path lexically and refuses it as outside every root before the
    resolver is called (§3.3). `under_roots(resolved, context)`, `containing_root` and
    `in_unattended_region(resolved, context)` are exposed, so the shell's descriptor re-check
    shares the rule.
  - `classify(name, head) -> Kind`, and the table.
  - `handoff_refusal(kind, head, mode_bits, *, page_policy=True)`: the exec bit, `#!`, a
    `[Desktop Entry]`, a kind outside the allow-list, a refused name, and for HTML, with
    `page_policy`, `page_refusal` of the head (§2.2). It applies to either mode. `page_refusal(html)`: a meta refresh or an ESC byte anywhere in the
    bytes; the shell calls it on the whole of a page it copies.
  - `mime_refusal(kind, mime)`: the type `xdg-mime` reports for the exact path to be launched;
    for text, only the explicit `_TEXT_TYPES` pass, and the executable, shell-script and
    desktop-entry types are named as refused (§2.3); fails closed on an unknown type or none.
  - `launch_path_refusal(resolved)`: for an ORIGINAL, absolute, no leading `-`, no refused
    character in the resolved path (§3.6).
  - `decide(placed, kind, context) -> Action`, its defaults named (`HTML_ATTENDED`,
    `HTML_UNATTENDED`, `HTML_COPY_WHEN_UNATTENDED`, `TEXT_COPY_WHEN_UNATTENDED`), one place each to
    change.
  - `copy_name(kind, content)` and `with_csp(html: bytes) -> bytes` for the CSP copy (the route of §2.3; it
    begins with a UTF-8 BOM, §2.3).
- **`pptmstr/localfiles_shell.py`, the shell.** Every filesystem and process call is a field of
  `Ports` (`open_fd`, `fstat`, `read`, `fd_path`, `stat_path`, `realpath`, `xdg_mime`,
  `xdg_default`, `launch`, `now`, `copy_dir`, ...), so a test needs no real desktop; the copier's
  directory work calls `os` on the directory `Ports.copy_dir` names.
  - `resolve(path, roots)` is the bounded resolver (§3.3 step 2). `identity_of`, `Identity`.
  - `_prepare` (placing, `_opened`, the capped `_read`, `classify`, the refusals, `decide`),
    `_stage` (the copy, from the descriptor's bytes, by `_Copier.write`, with `page_refusal` over
    all of an HTML page and then `with_csp`) and `_typed` (`xdg-mime` type and handler): PREPARE,
    giving a `Prepared`. `_launch`, with `_original_refusal` and `_unchanged_since_asked` for an
    ORIGINAL and `_Copier.verify` for a COPY: LAUNCH (§3.8). The opener is `links._spawn`.
  - `_Facts` (the map, §4.3), `Fact` and `FactState`, `_look`.
  - `Rungs` and `inputs_for(record, fleet, settings, seen) -> LinkInputs` read a session's rung and
    directories off the snapshot as text (§3.7). `roots_for(record, fleet, settings) -> Roots`
    (`roots`, `unattended_roots`, `unattended_regions`, all resolved) is the **one** place the root
    set is computed (§3.4, choice 2 option B): the session's resolved `cwd`, every fleet session's
    resolved `cwd`, the worktrees directory, the briefs directory and `Settings.extra_link_roots`,
    with the guard (a `cwd` that is `/`, the home or an ancestor of it is dropped, and an
    `extra_link_roots` entry that is `/` or the home is dropped with a log line) and the
    unattended narrowing of §3.7. It reads the filesystem, so it is the worker's to call. `Roots`
    feeds `make_context`, which makes `LinkContext.roots`.
  - `LocalFiles`: the frame's handle (`peek`, `request`, `hover`, `context`, `new_sweep`, `click`,
    `confirm`, `drain`, `close`; a `PrepareDone`, `LaunchDone` or `Gone` is an outcome) over the
    two worker threads of §4.2, `localfiles` and `localfiles-facts`. `confirm_lines(prepared)` and
    `shown(text)` make what the modal draws drawable (§3.5).
- **`gate.py`:** `LocalReading` (a context, `peek`, `request` and what a read decided),
  `read(source, theme, links)`, the `_READING` `ContextVar`, `_validating` (a `file:` address is a
  link only while a read is of one session's words), and the `_local_paths` rule with
  `_linked_files`, `_linked_code` and `_mark_missing`. **`views.py`:** `links=` on
  `document`/`markdown`/`stream`, `_Entry.links`, `follow_local_links` and `_local_followed`
  (a `_Followed` for a context, whose click calls the local gate and whose hint is
  `LocalFiles.hover`), `LocalSeam`, and the re-read on a changed fact (`_reading`,
  `_facts_changed`). **`transcript_pane.py`:** `draw(..., link_context=...)`. **`app.py`:**
  installs `LocalFiles` and `follow_local_links` once beside `follow_links`, makes the context
  (`_link_context`), starts the sweep and drains the outcomes beside `_draw_not_done`
  (`_read_local_links`, `_link_refused`), draws the confirm modal (`_draw_link_prompt`), keeps
  `AppState.link_rungs`, and closes the worker at exit (`_close_local_files`). **No viewer is
  built:** it is the likely later step, a modal in `charter_form._modal`'s pattern.
- **`settings.py`:** one new field, `Settings.extra_link_roots` (a tuple of paths, default empty),
  read from `settings.json` and written by no session (§3.4), shown with a note in
  `settings_dialog`. It is the only new setting, and it is what makes B reversible toward C
  without a code change.
- `links.py` changes by one thing: `_spawn` also requires `os.path.isabs(argv[1])` when it is
  not a URI. Its policy tests do not change.

### 6.2 Tests (refusals first; each named for its hazard, STYLE.md section 2)

**parse**
- `file://otherhost/x`, `file:////x`, `file:///x?q=1`, `file:///x#frag` (not a line), `file:///`,
  `file:` with nothing, `~root/x`, `$HOME/x`, `C:\x`, `\\host\s`, `//host/x`, `-rf`, and a
  600-character name all refused or not claimed, with the right reason.
- `%0A`, `%00`, `%E2%80%AE`, `%C2%A0` in an otherwise good href are refused **after** decoding,
  though each passes `links.followable`'s check on the encoded form. `%252e` is not decoded twice.
- `javascript:alert(1)` is not claimed and `links.followable` refuses it; `javascript:12` is a
  path. **`links.followable("file:///etc/passwd")` and `("a/b.md")` still refuse** (the backstop).
- `a.py:12`, `a.py:12:3`, `a#L12`, `a#L12-L20`, `a#L12C3`, a line of 0, and a line of 10**9.

**roots_for and the guard** (§3.4; a real temp tree for the paths, a stub fleet and settings)
- The attended set is exactly the five sources of §3.4, with `Settings.extra_link_roots` last, and
  a session's own `cwd` counts once when a sibling has the same one.
- **A session `cwd` of `/`, of the home, and of an ancestor of the home** is not a root, neither for
  its own links nor in another session's set. Its relative link is refused with a reason naming the
  too-wide `cwd`. A `cwd` that is a subdirectory of the home is admitted.
- **An `extra_link_roots` entry of `/` and of the home** is refused with a log line, the log line
  asserted, and the other entries still apply. A subdirectory of the home is admitted.
- The guard does not depend on spelling: `~`, a trailing slash, a symlink to the home and
  `/home/x/.` are each the home after resolution.
- **A path in `~/Source` is refused** when one fleet session's `cwd` is `~` and none is under
  `~/Source`: B did not silently become C.
- The unattended set (§3.7) drops a wide `cwd` the same way.
- **Mutation:** with the guard removed from `roots_for`, the `~` cases fail.

**place** (a real temp tree, since symlinks are the point)
- `../` out of the base; `a/../../x` through a symlink `a`; a symlink in the root to outside;
  a symlink loop (`tree.placed` says unplaceable: refused, not "placed"); a symlink to inside, allowed;
  a root that is a symlink; `/work/proj-evil` against root `/work/proj`; a credential path inside
  `$HOME` when `$HOME` is a root; `/proc/self/environ`; `/dev/zero`; a FIFO (**the test has a
  timeout; a hang is the failure**); a directory; a socket; a relative path with no base.
- **The swap**: a parent component replaced by a symlink after `place` and before `open` (a hook
  between them in the injected `open_fd`) is refused by the descriptor's path check. The same
  test with that check removed fails (mutation, STYLE.md).
- A file that grows or reports `st_size` 0 is read to the cap and no further.

**classify and decide**
- An ELF named `.md`, `.txt`, `.html`, `.pdf`; a `#!` file named `.html`; a `[Desktop Entry]` named
  `.md`, `.txt` and `.html` (refused for hand-off); `.desktop`, `.sh`, `.jar`, `.AppImage`, `.lnk`,
  `.url`, `.app/`, `.docm`, `.deb` (refused for hand-off by name, **even when text**: there is no
  viewer); a file with an exec bit named `.md`; `x.md.exe`; upper case suffixes; no suffix; a PDF
  with the wrong magic; an SVG (refused).
- **`mime_refusal`:** `text/x-shellscript` for a `.md` (§0's `a.md`), `application/x-executable`
  through a symlink (§0's `g.md`), and an unknown type, all refused.
- **`launch_path_refusal`:** a resolved path holding a newline or a bidi override, and one that
  starts with `-`, refused.
- **`decide`:** ORIGINAL against COPY across attended and unattended, and inside and outside an
  unattended region, with the defaults and with each narrower constant put back.
  Over every combination of the page routes and the three copy constants, an unattended context
  is never more permissive than an attended one (refused < copy < original). `REGION_COPY` alone
  turns a region file into a copy, for an attended writer too, and the writer constants leave a
  region file for an attended writer alone. `application/xhtml+xml` is an allowed HTML type, on the
  original and on the copy (named `.html`). A resolver whose second answer for a root is `/` does
  not make `/` a root: the context keeps the guarded resolution.
- **The swap at LAUNCH** (a real temp tree): between PREPARE and LAUNCH the file is replaced by
  another file of the same name, a symlink to an executable, a file with the exec bit added, and
  content beginning `#!`. Each is refused. With the identity check removed, at least the first
  passes wrongly (mutation, STYLE.md).
- **The copy:** its name matches `^[0-9a-f]{16}\.(html|pdf|png|jpg|gif|webp)$` for every input name
  including ones that begin `-`, hold a newline or a bidi override; mode `0600`, no exec bit;
  the directory is `0700` and is refused when it is a symlink or another user's; the argv is
  exactly `[opener, that path]`; `xdg-mime` disagreeing with the kind refuses (the injected
  `xdg_mime`), the case `g.md` in §0.
- `with_csp`: a document with a BOM, with a doctype, with none, with a `<head>`, and one that
  already holds a CSP meta; the policy is the first element after the doctype.

**policy matrix:** `AUTONOMOUS` against every row of §3.7, with the defaults (the attended roots,
text and HTML the original, in a region too, confirm always) and with each narrower constant put
back by the `narrower_treatment` fixture (narrower roots, text as a COPY, HTML refused, the copy
with scripts blocked in a region); `STRICT` and `PERMISSIVE` against the same; `Recalled`.

**the frame thread** (the wiring tests of `test_link_wiring.py`, extended, per STYLE.md "test the
wiring, not only the unit")
- With `os.stat`, `os.path.realpath`, `os.open` and `subprocess.Popen` patched to fail the test,
  `refusal(destination)`, `_say_a_refusal` and the `_local_paths` rule over a text full of paths
  pass: only the worker may touch them.
- A click submits exactly one job and the handler returns before it runs; a confirm submits exactly
  one more.
- A view with no context leaves every local destination refused (the opt-in).
- A view's re-read happens when a negative becomes positive and not otherwise; a stream never
  links a bare token; a literal view never links.
- **Mutation:** each refusal's test fails when its check is removed from the current code.

**Added with the review's fixes** (each written as a failing test first and then made to pass, and
each new check mutation-tested: removing it fails a named test; reported by the three fix builders
[relayed, not re-run by this record's editor]):
- `page_refusal`: fifteen spellings and quotings of a refresh, one inside a comment, with and
  without a BOM, a character-reference spelling, the near-misses that must not be refused, and the
  reviewer's ISO-2022 input; a refresh and an ESC placed past 64 KiB are refused at staging with no
  copy left, and a clean 70 KiB page copies whole. `with_csp` always begins with one BOM.
- `place` with a recording resolver: `/net/attacker.example/x.md`, `/afs/...`, `../../../../net/x`,
  `/work/proj/a/../../../net/x.md`, `~/...`, `/`, `/work` and a sibling prefix make no resolver
  call. The shell's `resolve` with an `lstat` and `readlink` spy: a symlink out of a root costs one
  `readlink` and no `lstat` under the outside tree; two roots; a loop with and without a bound; and
  `resolve(path)` equals `tree.placed` over ten shapes of path.
- Every type of `_TEXT_TYPES` passes; `text/x-ms-regedit`, `text/x-msdos-batch`,
  `text/x-systemd-unit`, `text/x-foo`, `text/x-`, `text/x`, `application/x-perl`, `-ruby` and
  `-php` and `text/x-perl`, `-ruby` and `-php` are refused.
- A hundred thousand `)`, `]`, `}`, `.` and `a/b.md` runs finish under half a second, with exact
  trimmed ends; a run over `BARE_MAX` is no candidate.
- Rungs: AUTONOMOUS and then restarted STRICT keeps the unattended treatment and the region, pure
  and through `_restart_as`; a frame notes a session and forgets none.
- Facts: a click is served while 500 facts are queued and the first look is held; a hung look does
  not hold the exit; `get` moves nothing; an eviction and an expiry bump nothing; the per-frame
  bound holds across three views; an evicted answer causes no re-read.
- Copy: the identity is of the descriptor (a swap of the name inside `os.replace` is refused at
  LAUNCH on inode), and a symlinked parent of the copies folder is refused with nothing written
  outside it. LAUNCH re-opens the path after the query: a swap by rename and a write in place
  during the query are each refused. A type with no handler is refused at PREPARE.
- The confirm modal: none of Enter, Keypad Enter and Space answers it, with the harness set to
  `nav_enable_keyboard` (with `no_nav_inputs` removed, each does); Open is disabled in the grace
  period and until a frame with the mouse up.

**Not in these tests, and so not claimed:** any handler launching anything, and so whether a real
handler runs a swapped symlink (§3.8); a real browser's treatment of the CSP meta, a refresh or a
charset; macOS; KDE and GNOME handlers; a real autofs or NFS mount (only an `lstat` spy); a real
hello_imgui window. §8.3 lists them.

---

## 7. The operator's choices, in the order that blocks the build

Choice 1 is **decided**, by the operator. Choice 2 was **delegated by the operator to the lead, who
chose B** (§7.2). Choices 5, 6 and 7 are **settled by the session**, as the conservative and
reversible reading, and the coordinator agreed (message c-c14bb8f95afa [relayed]).
Choices 3 and 4 are **decided**, by the operator (§7.3, §7.4): one named place to change each.

### 1. What a click on text, source and Markdown does: DECIDED, "(b) for now"

**The operator's words, verbatim:** "(b) for now". **Source:** the operator, in the coordinator's
conversation, 2026-12-23, relayed by the coordinator on this session's link in message
c-dad8d1dfade6 [relayed].

Meaning: text, source and Markdown open in the **system handler**, as the ORIGINAL resolved path.
The in-pptmstr viewer (the options below) is the likely later step, and is **not built in this first
build**; the gate keeps a place for a View action (§3.5). The first draft recommended (a); the
operator chose otherwise, and §2 and §3 above follow the choice.

The options as they were put, for the reasoning:

- (a) Show it in pptmstr's own viewer, at the line. Builds a viewer (the largest new piece of this
  feature): a modal with the resolved path in its header, Markdown rendered, source monospace
  with line numbers and the line marked, a "copy path" action. Honours `:line`, starts nothing,
  involves no handler, cannot be raced (the bytes are read once). **Not chosen now; the likely
  later step.**
- **(b) Hand it to the system's handler. Chosen.** Smallest build. Loses the line. Opens whichever
  program the desktop associates with `.md`, which is usually an editor and may do things on open.
  Not compatible with a copy-based hand-off (an edit of a copy goes nowhere), so it opens the
  original by path, which is the race §2.3 describes and §3.8 narrows and states.
- (c) Open it in the operator's editor at the line. Needs a configured editor command (choice 6).

### 2. Where a link may point (§3.4): delegated to the lead; the lead chose B

**Attribution, so the record is not misread.** The operator did not choose this. They were asked and
answered, verbatim: "Tell the lead to self evaluate these." **Source:** the operator, in the
coordinator session's conversation, 2026-12-23, relayed by the coordinator in c-591a78451484
[relayed]. The delegation covers this choice only; choices 3 and 4 were the operator's, and are answered (§7.3, §7.4). The lead
chose **option B**.

The options as they were put: A, the session's own `cwd`. B: that plus every session's `cwd` in the
fleet, pptmstr's worktrees and briefs directories, and a setting for more. C: all of `$HOME` less
credentials. D: anywhere readable less credentials. The roots chosen, and the guard, are in §3.4.

**The lead's reasoning**

1. **Allow-list over deny-list, again.** §3.2 argued it for kinds, and the same argument decides
   roots. C and D make the credential list (a deny-list) the only fence, and a deny-list holds only
   what was known when it was written: browser profiles, keyrings, `~/.config/*` tokens,
   `~/.local/share/*` and the rest of what is not on the sandbox's list. B is an allow-list derived
   from where the operator's sessions actually work.
2. **A fails the request.** It refuses the operator's own motivating example, an HTML guide in
   another session's worktree.
3. **Every root is a swap window.** Under choice 1 (b) an original is handed to a handler by path,
   so every root is a place where §3.8's window applies. That argues for the smallest set that
   serves the use, which is B and not C.
4. **B is reversible toward C.** Widening is a settings change (`Settings.extra_link_roots`), not
   code. The settings field is new behaviour of a small kind, and it is part of this choice's
   reversibility. The root set is computed in one function (`localfiles_shell.roots_for`, §6.1), and
   the core only reads `context.roots`.

**The guard** (§3.4) is part of the choice and not an afterthought: a session `cwd` that is `/`, the
home or an ancestor of it is not a root, and an `extra_link_roots` entry of `/` or the home is
refused with a log line. Without it, one session started in `~` makes B into C for the whole fleet.
Widening to the home stays an explicit choice of a subdirectory. Tests: §6.2.

**What would make the lead change it**

- The operator repeatedly meeting refusals for legitimate files outside B. That means extending
  `extra_link_roots`, or revisiting toward C with a larger credential list.
- Evidence that a fleet session's `cwd` is broader than its project, for example `~/Source`. Then the
  cross-session roots would narrow to worktrees and repos only.
- A session started in a directory the guard does not cover: `~/.config`, `~/.local`, `/tmp`, `/etc`
  and the like are admitted as a `cwd`, and become a root for the whole fleet (§3.4, §8.2).
- Decision 4 was answered "Same as attended" (§7.4), so an unattended session's roots are this set
  (`UNATTENDED_ROOTS_NARROWER` is off). The narrower set stays in the code, behind that constant.

### 3. What a click on an HTML file does (§2.5): DECIDED, "Open original with scripts"

**The operator's words, verbatim:** "Open original with scripts", to the question "pptmstr local-file
links: when you click a link to a local HTML file, what should happen?". **Source:** the operator,
decision dq-d465d387acf1, raised in the coordinator's session and relayed to this session in the
coordinator's message c-bc56ba29aa67, dated 2026-12-30 UTC [relayed].

Meaning: a click on a link to a local HTML file, after the confirm, hands the browser the **original** resolved path, and the page's scripts run. `HTML_ATTENDED` is
`HtmlRoute.ORIGINAL_WITH_SCRIPTS`; the copy route (`SCRIPTS_BLOCKED_COPY`, `with_csp`,
`page_refusal`) stays in the code behind the same constant, so going back is one constant
(`HTML_ATTENDED = SCRIPTS_BLOCKED_COPY`), which an unattended session follows, since it takes the
less permissive of the two page routes (§3.7).
Everything that stops an original of text stops an original page: roots, credentials, the exec bit,
`#!`, `.desktop`, the type from `xdg-mime` (which must be `text/html`), the handler, and the
identity re-check at LAUNCH. The confirm is always asked. Who wrote the link does not change the
route (§7.4).

The options as they were put, for the reasoning:

With no viewer, the first draft's option A (show it as source) **no longer exists in this first
build**. The options are three:

- **Refuse HTML.** Safest. The operator who wants a rendered guide cannot get one from pptmstr, and
  the reason says why.
- **A COPY with a Content-Security-Policy meta tag injected at its head**, with scripts, network,
  forms and `<base>` off, in the browser, after the confirm. The page renders; its inline CSS and
  `data:` images work; its scripts and its relative assets (CSS, images and scripts beside it) do
  not. A guide that needs JavaScript to show anything shows nothing. A meta CSP applying to a
  `file:` page, and to everything after the tag, is from the CSP specification and MDN's page says
  only that the meta form "does not support all CSP features" [unverified for `file:` in a real
  browser]; the build is therefore done with a probe file (`<script>` that writes "SCRIPT RAN")
  the operator can open to see for themselves. A link click in the page still navigates: the CSP
  cannot stop that, and the modal says so. A page that redirects itself with a meta refresh, or
  holds an ESC byte, is not copied at all (§2.2): a refresh navigates with no click, to the
  original (which runs its scripts) or to a `https:` address (which carries data out), and no
  directive stops a navigation. The copy begins with a UTF-8 BOM (§2.3).
- **The original, scripts running**, after the confirm. **Chosen** (for an attended session). The page works as its author meant; a
  model-written script runs in the operator's browser with the operator's network, and the original
  is opened by name (§3.8). The first draft held it back from an unattended session in every
  option; choice 4 did not (§7.4).

The first draft's provisional recommendation was the CSP copy for an attended session and refusal
for an unattended one. The operator chose the third option; whether it holds for an unattended
session's link was choice 4's, and was answered the same way (§7.4).

### 4. Whether an unattended session's links are treated differently (§3.7): DECIDED, "Same as attended"

**The operator's words, verbatim:** "Same as attended", to the question "pptmstr local-file links:
should links written by autonomous (unattended) sessions get the same treatment as attended ones,
or a narrower one?", whose options were "Middle ground", "Narrower for autonomous" and "Same as
attended". **Source:** the operator, decision dq-9426f58c1ffa, raised in the coordinator's session
and relayed to this session in the coordinator's message c-dd61fb2da96b, dated 2026-12-30 UTC
[relayed].

Meaning: there is **no autonomous-specific treatment**. An unattended session's links open under
the attended roots (`UNATTENDED_ROOTS_NARROWER = False`); its text is the ORIGINAL
(`TEXT_COPY_WHEN_UNATTENDED = False`); its pages are the ORIGINAL with scripts running
(`HTML_UNATTENDED = ORIGINAL_WITH_SCRIPTS`); and text and pages in a directory an AUTONOMOUS session
writes are the original too (`HTML_COPY_WHEN_UNATTENDED = False`; the region is its own constant,
`REGION_COPY = False`). The confirm is asked, and says "from a session nobody was watching".
Kept, behind those constants and not removed: `HtmlRoute.REFUSED` and `SCRIPTS_BLOCKED_COPY`,
`with_csp`, the copy route, `LinkContext.unattended`, `unattended_regions`, `in_unattended_region`,
`Rungs` (it feeds the `unattended` flag, which now changes no decision), and the narrower root set
in `roots_for`. Turning the narrower treatment on is flipping the constants and nothing else, and
the tests put each of them back (`narrower_treatment`).

**The region rule is its own constant, and the coordinator settled it off.** `REGION_COPY` alone
decides whether text or a page in a directory an autonomous session writes is a copy, for any
writer; the `*_WHEN_UNATTENDED` constants govern the writer only. **Settled by the coordinator,
not ruled on by the operator** (source: c-fd1faf94c5f7, reading the operator's decision
dq-9426f58c1ffa): the case "an attended session's link to a file in a directory an autonomous
session writes" was not put to the operator by name. The copy rule appeared in the decision only
under "For links from an autonomous session", and the chosen option, "Same as attended", was
described as "Every link opens the same way whoever wrote it: HTML originals with scripts,
originals of text files, all session folders". The coordinator took `REGION_COPY = False` to be
consistent with that answer: an autonomous session's links nearly always point into its own
directory, so they carry the same file and the same race the operator accepted, and turning
`REGION_COPY` on would make nearly every such link a copy again. Flipping it is the constant and
nothing else.

The options as they were put, for the reasoning (the first draft recommended the first):

- **Narrower for autonomous: narrower roots, no HTML, always confirm.** The click is the operator's
  either way; the reason is that nobody read what that session did. Costs: an autonomous session's
  guide in a sibling worktree is not openable until the operator opens it attended.
- Middle ground: the coordinator relayed the name of this option and not its terms; they are not
  reproduced here.
- **Same as attended: one policy. Chosen.** Simpler, and it spends the autonomous rung's difference
  for nothing.

**The question the coordinator asked to be named here, which decision 1 made necessary:** how does
an AUTONOMOUS session's write access to the target's directory bear on an ORIGINAL hand-off? An
original is opened by name some time after our check (§3.8), and an autonomous session can write
any directory under its `cwd`, whoever wrote the link. The race belongs to the writer of the
directory, not to the writer of the reply.

**The first draft's recommendation, not taken:** hand over a read-only **COPY**, where edits go nowhere
and the confirm modal says so, when the link came from an unattended session **or** the resolved
path lies under any AUTONOMOUS session's `cwd` (its write region), whoever wrote the link. The
cost: an operator who clicks a path in an autonomous session's worktree cannot edit what opens, and
a fleet with many autonomous sessions turns more clicks into copies. The core's `decide` still has
it, in one place each for text and for HTML, off. Whichever way it was answered, "unattended" means the least-watched
rung the session has run under in this process, not only the one it runs at (§3.7).

### 5. Whether a hand-off asks first (§3.5): settled by the session

**Every hand-off asks first, in a modal that shows the resolved path, the type and the handler.**
Reason: it is the "show the resolved path before opening" step; it costs one click; and with an
original now handed over it is also the moment PREPARE's facts are fixed and LAUNCH's identity check
compares against. It is reversible: relaxing it later for images and PDFs from attended sessions is
a change to one branch, and tightening a loose rule after a launch cannot be undone.

Not taken: asking only for unattended sessions and HTML; never asking (the hover tooltip is the
only disclosure).

### 6. Whether to ship "open in my editor at the line": settled by the session

**No editor action in this first build.** Reason: it is the one path where a model-written path
would reach a launcher under a command the operator configured, and editors do things on open
(Emacs file-local `eval`, Vim modelines, VS Code's workspace trust) [unverified, not read here].
The system handler of choice 1 is, on most desktops, already an editor for text; a second route
adds a launcher and a setting (`Settings.editor_command`) for the gain of a line number. Adding it
later is additive, so shipping without it is reversible and shipping with it is not.

### 7. Where the links are live in the first build: settled by the session

**The transcript pane only (the session's own output and reasoning, `_MARKDOWN_KINDS`).** Reason: it
is where `path:line` citations are, and where the session whose `cwd` is the base is known (§1.4).
The context is passed per call site (§5.1), so the decision and concern bodies, the brief pane (with
the **session's** `cwd` as base, the operator having written the entry for it) and the inbox and
board can each follow by passing a context, with no change to the gate. Not taken: every pane that
renders markdown, which needs a base for each, and most panes have none.

---

## 8. What the review found, what was left, and what was not established

An adversarial review by a non-writer read the build (the record, `localfiles.py`,
`localfiles_shell.py`, `links._spawn`, and the wiring in `gate`, `views`, `app` and the transcript
pane) and tried to make a click execute something, open outside the roots, or touch the
filesystem on the frame thread. It found sixteen things, by reading, and ran nothing; the three
fix builders reproduced each as a failing test where a test can show it. This section says, per
finding, the rule as it holds now and where it lives, then what was left with the reason, then what
nobody measured. Attributions as at the top: a line marked [relayed] is a builder's report that
this record's editor did not re-run; the rest is [read] in the tree at the tip.

### 8.1 Each finding, and the rule that holds

The numbers are the review's, most severe first.

1. **A page that redirects itself.** The HTML hand-off as a copy is refused when the page holds a
   meta refresh, anywhere, comments included (`page_refusal`, §2.2), at the staging of the copy over
   every byte. An original is not asked: its scripts run (§7.3), and a script can navigate. The modal says what a click in the page
   can still do: "scripts blocked in this copy; links in the page can still open other pages"
   (§3.5). What remains is a link the operator clicks in the page, and it belongs to open decision 3.
2. **A charset that swallows the policy.** An HTML copy always begins with a UTF-8 BOM and then the
   policy meta (`with_csp`); a page holding an ESC byte is refused; the doctype pattern spans no
   control byte (§2.2, §2.3). Not tried in a browser (§8.3).
3. **Showing a reply makes the worker resolve paths outside every root.** A path that is
   outside every root once collapsed as text is refused with no lookup (`place`), and the shell's
   resolver stops, with no further `lstat`, at the first prefix that is neither inside a root nor
   an ancestor of one (§3.3 steps 1 and 2). Looks run on their own thread, so a look that hangs
   stalls the facts and not a click or the exit (§4.2). What is not covered is §8.2.
4. **The rung a session ran under.** A session is judged by the least-watched rung it has run
   under in this process (`Rungs`, §3.7). Under decision 4 ("Same as attended") this is moot: the
   rung feeds a flag that changes no click. It applies only with the narrower constants on.
   What is not covered is §8.2.
5. **The `text/x-*` wildcard.** The types a text file may be are an explicit list, and
   Perl, Ruby and PHP are refused under every spelling (§2.3). The listed names are the residual
   of §8.2.
6. **The facts thrash.** `get` moves nothing; a pushed-out or expired answer moves no version; the
   per-frame bound is one count for the frame; a view treats an answer that is gone as no news; a
   click, a confirm and the exit cleanup do not queue behind facts (§4.2, §4.3).
7. **A quadratic trim on the frame thread.** A bare run over `BARE_MAX` is no candidate and the trim
   counts brackets once (§1.3).
8. **The copies folder.** The identity is of the descriptor, after the rename; the folder must be at
   its own path (§2.3); LAUNCH holds the copy to that identity, its mode and its owner. A content
   hash is not re-taken, and the same-user writer is §8.2.
9. **An unknown handler.** A type with no registered handler is refused at PREPARE (§2.3).
10. **Keyboard and double-click confirm.** Only a mouse click on Open opens the file (§3.5). That the
    harness's flag is the app's is §8.2.
11. **The swap during the type query.** LAUNCH opens the path again after the query and compares the
    identity once more (§3.8 step 5). What is left is the window after that last open.
12. **The guard is narrow.** Stated as a limit of the rule in §3.4. §8.2.
13. **Unattended regions.** A region is the `cwd` of a session that runs AUTONOMOUS or has run so in
    this process (§3.7). Under decision 4 this is moot: a file in a region is the original, as
    anywhere. It applies only with `REGION_COPY` on; the modal names a region file whatever the
    constants say.
    What a region misses is §8.2.
14. **A test name that overclaimed.** What the code does is the rule: a session whose rung is not
    known reads as unattended, and its directory is **not** a region, because nothing says it can be
    written unwatched; a session that has run AUTONOMOUS is both. The tests say each.
15. **PDF active content.** §8.2.
16. **A non-interactive STRICT or PERMISSIVE session.** §3.7 and §8.2.

**Behaviour changes the lead ratified, and where they hold:**

- A link written through a symlink that lies outside every root is refused without a lookup, even
  when the symlink points into a root (§3.3 step 1).
- A bare run over `BARE_MAX` is never a candidate, even if trimming would bring it under (§1.3).
- The text types are an explicit list; Perl, Ruby and PHP are refused under every spelling (§2.3).
- HTML with a refresh, or with an ESC byte, is refused anywhere in the file when it is to be a copy
  (§2.2); an original is not asked (§7.3).
- Every HTML copy starts with a UTF-8 BOM (§2.3).

### 8.2 Residuals, each with its reason

Each is a thing the code does not stop, or stops only by failing closed, and why it was left.

- **The guard admits `~/.config`, `/tmp`, `/etc` and the like as a session's `cwd`** (finding 12).
  `_too_wide` covers `/`, the home and its ancestors, because those are the cases where one session
  turns B into C for the whole fleet (§3.4); a denylist of more directories is a list of what was
  known when it was written (§3.2). A session started in `~/.config` makes it a root for the fleet,
  and the credential list is then the only fence for tokens under it that the list does not name.
  This is the reason to revisit choice 2 (§7.2).
- **Regions miss a shared `.git` and processes outside the snapshot** (finding 13; only with the
  narrower constants on, `REGION_COPY` above all, since by default no region changes a click). An AUTONOMOUS
  session in a linked worktree can write the main repository's `.git`; if a fleet session works in
  the main checkout, files under that `.git` are in an attended root and outside every region, so a
  text file there is handed over as the original. And `~/.pptmstr/worktrees` is a root as a whole,
  so a worktree of an autonomous process that is not in this snapshot (another pptmstr instance)
  is also handed over as the original. A region is built from the sessions pptmstr can see; a
  writer it cannot see has no region, and the alternative (every root is a region) turns every
  text click into a copy, which choice 4 did not ask for.
- **A script in an opened page runs with the operator's browser profile and network** (decisions 3
  and 4). A model-written page that any session links to, an AUTONOMOUS one included, and the
  operator confirms, runs its scripts as the operator's browser: with its cookies and sign-ins, its network and whatever a
  `file:` page may read. The confirm says so in one line; nothing here limits it, and which
  browsers let a local page read other local files was not measured. The copy route and its policy
  are the way back, one constant, `HTML_ATTENDED` (§7.3, §3.7).
- **The swap window of §3.8 applies to HTML too, and to files in directories an autonomous session
  writes.** A page opened as the original is opened by name after the last check, and a swap in that
  window is a swap to a page that then runs. Text and pages in a directory an autonomous session
  writes are now handed over as originals (decision 4), where the first draft made them copies for
  this reason: the writer of the directory, which an autonomous session can be, is the attacker of
  that window, and the operator accepted it. `REGION_COPY` closes it for the files in a region,
  and no more than the sessions pptmstr can see; the modal says a file is in one.
- **An unattended session's links reach every attended root** (decision 4). The narrower set was
  its own `cwd` and the briefs directory. Under the same set the guard of §3.4 and the credential
  list are the only fence for what the roots hold. `UNATTENDED_ROOTS_NARROWER` narrows it.
- **The refresh and ESC refusals apply to the copy route only.** An original page is not refused
  for either: the scripts of an original can navigate and re-decode as a meta element can, so the
  refusals would protect a policy that is not there. Nothing else is relaxed for an original.
- **PDF active content is left to the PDF viewer, and is unmeasured** (finding 15). JavaScript, launch
  actions and embedded files in a PDF are the viewer's to refuse. The design treats a PDF as a
  COPY with the bytes checked for the `%PDF-` signature and nothing more; scanning a PDF for active
  content is a parser pptmstr does not have, and which viewers act on which was not measured.
- **A non-interactive STRICT or PERMISSIVE session is treated as attended** (finding 16). `interactive`
  is on the driver's session and not on `AgentRecord` (§0), so nothing at render time says no one is
  attached. The impact is low by the reviewer's reading of the driver [relayed]: such a session's
  writes are denied, so it has few files of its own to link; adding the field to the record is a change the feature does not make silently.
- **The record of rungs knows only what this process has seen.** A session recalled from a session
  file that says STRICT, after an AUTONOMOUS run in an earlier process, is treated as attended: the
  file does not say what it ran under before. A recalled session with no rung at all is
  unattended (§3.7).
- **Same-user writers of the copies folder** (finding 8). The folder is `0700` and ours, and any
  process running as the operator can write it. LAUNCH holds a copy to the identity of the
  descriptor it was written through, its mode and its owner, and does not re-hash it; a swap
  between the rename and the `fstat` is not closed. By the reviewer's reading of the gate, no
  session can do this silently, so the process that can already owns the account [relayed].
- **A resolved path through a lookup that hangs under or above a root.** The bounded resolver
  stops at a prefix outside every root, but it still `lstat`s the components of a root and of its
  ancestors, and the context's own roots are resolved unbounded on the worker that serves a click
  (`roots_for`), so a root that is a dead mount stalls the click worker until it answers. The
  roots are the operator's and the fleet's own directories and not a model's choice; they are
  not made safe against a dead mount here. [read, not exercised]
- **The listed text types are the residual of the explicit list.** A package that registers a
  handler that acts on a *listed* type when it opens a file widens what a click can run; that is
  the cost of allowing source files, and the modal names the handler ("opened by"). Perl, Ruby
  and PHP are not listed under any spelling, so a handler an interpreter registers for them is
  never reached (§2.3).
- **The reason for a refused symlink names three causes.** The resolver answers None for a loop, a
  path that leaves every root through a symlink and a path that cannot be placed, so the reason
  says all three: "the path loops, leaves every root through a symlink, or cannot be placed". The
  operator cannot tell which; telling them apart would change the resolver's contract.
- **macOS refuses every PREPARE, because there is no `xdg-mime`.** The query answers nothing and the
  type check fails closed ("the file's type could not be read"). Nothing is skipped; nothing opens. A macOS type check is a build of its own and is not made here. `F_GETPATH` was not run.
- **A copies folder whose own spelling runs through a symlink is refused.** `XDG_RUNTIME_DIR` on a
  symlinked mount, or macOS's `/var`, makes the descriptor's path differ from the expected one. That
  fails closed, and a copy is not made at all there; a copies folder whose path has no symlinked
  component (`XDG_RUNTIME_DIR` or `XDG_CACHE_HOME` set so) is accepted.
- **The confirm modal's keyboard and grace-period behaviour was tested with a harness that sets
  `nav_enable_keyboard`.** Whether hello_imgui sets the flag in the app is unmeasured, the
  window flag `no_nav_inputs` holds either way, and nobody has seen the modal in a real window.
- **The meta CSP and charset behaviour in a real browser is unmeasured.** That a meta policy
  stops scripts and the network in a `file:` page, and that a BOM beats a `<meta charset>`
  and an ISO-2022 doctype, rest on the specifications and on tests of the bytes, and not on a
  browser.
- **The handler behaviour on KDE, GNOME and macOS is unmeasured.** No `xdg-open`, `kde-open5`,
  `gio open` or `open` was run: what a handler does with a file whose name lies about it, or
  with a symlink swapped in after the last check, is not known (§3.8). A COPY does not depend on
  it; an ORIGINAL does.

### 8.3 What was not established

- **Nothing was launched.** No `xdg-open`, `kde-open5`, `gio open` or `open`, no browser, no PDF
  viewer. What a handler does with an executable whose name says `.txt`, or with a symlink to an
  executable swapped in after our check, is unmeasured on KDE, GNOME and macOS. The design needed
  not to depend on it for a COPY. **For an ORIGINAL it does depend on it**, and so §3.8 states the
  remaining risk rather than claiming it closed.
- **The meta CSP** blocking scripts and the network in a `file:` page, in Firefox and Chrome, and
  the BOM beating a meta charset and an ISO-2022 doctype. MDN's CSP page does not say, and was the
  only source read.
- **Browsers' cross-file reads** from a local page: unmeasured. §2.5 relies only on the page running
  its own code.
- **`F_GETPATH`** as the descriptor's path on macOS, and the macOS opener, are not run. The
  Linux `/proc/self/fd/N` readlink is the default `Ports.fd_path`, which the shell's tests use on
  real temporary files [read in the tests].
- **A real autofs, NFS or `sshfs` mount.** The bounded resolver is tested with an `lstat` and
  `readlink` spy, which shows what it does not look at; no host was reached either way.
- **imscribe 0.3.0.** The checkout read is 0.2.0. The lead checked the 0.3.0 installed in
  `~/Source/pptmstr/.venv`: it still calls `parser.parse(source)` without a user `env`,
  and still has `_link_color` and `hovered_link` [read by the lead; relayed here, not re-read by
  this record's editor]. The claim of one ink and no per-link style is of 0.2.0 and is inferred, not
  read, for 0.3.0. The reviewer read that the singleton parser `parse_markdown(reader=None)` uses is
  the one `gate._validating` is installed on, with no parse cache in 0.3.0 [relayed]; a later
  imscribe that caches parses by source, parses on another thread or is called with `reader=` options
  would get a different parser object, and then a `file:` address stays text, which fails closed.
- **Whether a sub-agent's `cwd` is its parent's** when it works elsewhere: `model.py` says it is
  inherited at launch; pptmstr cannot see a later change.
- **`interactive`** is not on `AgentRecord`, so a session "with no operator attached" but not
  `AUTONOMOUS` cannot be told at render time (§3.7, §8.2).
- **The real window.** No frame was drawn for any of this in a real display; the tooltip, the marks
  and the confirm modal are tested against ImGui contexts made by the tests and not against the
  app's.
- **What the identity check and the refusals of §3.8 buy against a real swap loop** is not known:
  the swaps in the tests are made at chosen moments (between PREPARE and LAUNCH, inside the
  query, inside the rename), and no test can say what a handler does after them.
- **The tree-wide gate, and Python 3.12 to 3.14.** The builders ran the localfiles, links, typeset,
  transcript-pane, app, settings and restart tests on this machine's 3.11, with ruff, black and
  mypy [relayed]; the full gate is run once by a non-writer on the final tip, and 3.12 to 3.14 are
  left to CI.
- **The brief's base commit** `e5a7bb8` is not reachable in this checkout (§0).
