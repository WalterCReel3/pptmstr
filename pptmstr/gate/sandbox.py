"""
The containment configuration, as a value.

``planning/2026-09-03-a-dangerously-autonomous-mode.md`` §8 fixes the settings that
make the dangerously-autonomous mode contained rather than merely under-gated. This
module builds them and does nothing else: no IO, no clock, no launch, and one variable
of the environment read (``denied_records``). A caller hands the result to
``ClaudeAgentOptions.settings``.

**Why a hand-built JSON string rather than the SDK's typed field.** The installed
``SandboxSettings`` TypedDict declares exactly seven keys -- ``enabled``,
``autoAllowBashIfSandboxed``, ``excludedCommands``, ``allowUnsandboxedCommands``,
``network``, ``ignoreViolations`` and ``enableWeakerNestedSandbox`` -- and
``SandboxNetworkConfig`` declares no ``strictAllowlist``. Three of §8's keys
(``failIfUnavailable``, ``credentials``, ``network.strictAllowlist``) have no slot in
those types even though the CLI documents them and §8c measured two of them working.
The transport validates nothing it is handed on this path -- with ``settings`` set and
``sandbox`` left ``None``, ``_build_settings_value`` returns the string untouched -- so
the extra keys survive at runtime; the obstacle is mypy, which this repository runs.
Going through ``settings`` as text is what lets the configuration be both complete and
type-clean. That survival is a property of *this* path only, and
``containment_settings`` states the condition the caller has to keep.

**Why it is one function with no parameters.** Every value here is load-bearing in the
sense §8 gives -- each closes a state in which the operator believes containment is on
and it is not. A parameter would be an invitation to relax one at a call site, where
the reasoning for it is not visible.
"""

from __future__ import annotations

import json
import os
import posixpath
from typing import Any

__all__ = [
    "ALLOWED_DOMAIN",
    "DENIED_CREDENTIAL_FILES",
    "containment_settings",
    "denied_channels",
    "denied_record_writes",
    "denied_records",
    "denied_settings",
    "denied_trust",
    "is_contained",
]

# One entry, and the reason is not thrift. §8b.4: the sandbox proxy allows on the
# client-supplied hostname and does not terminate TLS by default, so domain fronting is
# available through anything on this list. A second entry would be an exfiltration
# channel rather than a convenience.
ALLOWED_DOMAIN = "api.anthropic.com"

# §8's four first, then the credential stores a developer's home commonly holds: a
# token or key a contained command could read and print into the transcript. Each is
# a store a build reads only to authenticate, and the sandbox's network reaches no
# registry, so denying it costs a contained build nothing it could have used. A denied
# file reads as empty (the CLI binds ``/dev/null`` over it) and a denied directory as
# an empty one, so a tool that reads ``~/.npmrc`` on every call finds no settings
# rather than an error. ``~/.gnupg`` costs a signed ``git commit``, which is the
# operator's signature and not a session's to make. Left out on purpose:
# ``~/.gitconfig`` and ``~/.config/git`` (configuration, not credentials, and git
# reads them on every call), and the ``XDG_CONFIG_HOME`` spellings of ``gh`` and
# ``gcloud`` (only the default ``~/.config`` is named, for the purity reason below).
# ``~`` is left unexpanded on purpose: the CLI expands it in its own process, and
# expanding it here would put ``Path.home()`` -- an environment read -- inside a
# function whose whole contract is that it is pure.
DENIED_CREDENTIAL_FILES = (
    "~/.ssh",
    "~/.aws",
    "~/.claude/.credentials.json",
    "~/.claude.json",
    "~/.netrc",
    "~/.git-credentials",
    "~/.gnupg",
    "~/.config/gh",
    "~/.docker/config.json",
    "~/.kube/config",
    "~/.npmrc",
    "~/.pypirc",
    "~/.cargo/credentials.toml",
    "~/.config/gcloud",
    "~/.azure",
)


def denied_records() -> str:
    """
    The directory every session's records are in, as a sandbox path: what
    ``sessionfile.root()`` names, with the home directory left as ``~``.

    The rule is ``settings.config_dir``'s, spelled again so that this module imports
    nothing of pptmstr's and expands no ``~``: an absolute ``XDG_CONFIG_HOME`` is where
    the directory is, and anything else is ``~/.config``. That variable is read here,
    and it is this process's that is the right one to read: the records are wherever
    *this* process writes them. ``tests/test_sandbox.py`` holds the two spellings to
    one answer.
    """
    raw = os.environ.get("XDG_CONFIG_HOME", "")
    base = raw if raw.startswith("/") else "~/.config"
    return posixpath.join(base, "pptmstr", "sessions")


def denied_channels() -> str:
    """
    The directory every link's conversation is in (``channels.log.root``), as a
    sandbox path, beside ``denied_records`` and by its rule. Denied whole: no
    session reads a link by path, its own links included, because the peer tools
    are what check membership (2026-11-20 link record R9).
    """
    return posixpath.join(posixpath.dirname(denied_records()), "channels")


def denied_settings() -> tuple[str, str, str]:
    """
    The operator's own files under the configuration directory, as sandbox paths
    beside ``denied_records`` and by its rule: the settings file
    (``settings.settings_path``), the session list (``sessions.overlay_path``) and
    the team templates directory (``template_files.templates_dir``). pptmstr reads
    each as the operator's choice -- what is admitted and marked, the bookmarks and
    titles, what the next team is told -- so only the operator changes them.
    Denied to writes and not to reads: nothing in them is secret.

    These three and not the configuration directory. The directory holds the other
    denied entries, and how the CLI orders a write denial of a directory against
    the read denials of directories inside it is not something this build has
    measured.

    Each may be absent when a session starts: settings are saved on the operator's
    first change, and neither of the others is made until it is used. The CLI
    holds a ``denyWrite`` entry that is not there by binding ``/dev/null``
    read-only at the path, so a contained command can create neither the file nor
    the directory (planning/2026-11-20-a-lead-that-writes-outward.md, "Settings are
    the operator's to write").
    """
    config = posixpath.dirname(denied_records())
    return (
        posixpath.join(config, "settings.json"),
        posixpath.join(config, "sessions.json"),
        posixpath.join(config, "templates"),
    )


def denied_trust() -> str:
    """
    The operator's directory trust store (``trust.store_path``), as a sandbox path
    beside ``denied_records`` and by its rule. It says which directories an
    unattended session may work in, so a contained command that wrote it would be
    granting itself trust. Denied to writes and not to reads, as
    ``denied_settings`` is: nothing in it is secret. It may be absent when a
    session starts, and is held then as ``denied_settings`` describes.
    """
    return posixpath.join(posixpath.dirname(denied_records()), "trust.json")


def denied_record_writes() -> tuple[str, ...]:
    """
    What only pptmstr or the operator writes, as sandbox paths: the sessions root,
    the legacy ``boards`` directory ``boardsync.migrate`` moves logs out of at
    startup, ``briefs`` (``brief.default_root``), the links' conversations
    (``denied_channels``), which pptmstr reads back as what was said on a link,
    the operator's settings, session list and team templates
    (``denied_settings``), and the directory trust store (``denied_trust``).

    For ``filesystem.denyWrite``, because ``credentials.files`` is a read
    restriction -- upstream documents a ``deny`` entry there as "the same
    restriction that ``filesystem.denyRead`` applies" -- and the sandbox's write
    region is the session's directory. A session started in the home directory has
    all of them inside that region. pptmstr reads the first two back as what
    happened in a session, and the third is the premises a session acts on, which
    a session reads and must not rewrite -- so briefs are denied here and not in
    ``denied_records``. The fourth is denied to reads as well, and is here because
    that read denial says nothing about writes: a contained command could otherwise
    put words into a link's log that pptmstr would read back as said. The
    operator's files would let a command admit a connector for itself, or write
    the team the next launch is told to be, and the trust store would let it trust
    a directory for itself.
    """
    sessions = denied_records()
    config = posixpath.dirname(sessions)
    return (
        sessions,
        posixpath.join(config, "boards"),
        posixpath.join(config, "briefs"),
        denied_channels(),
        *denied_settings(),
        denied_trust(),
    )


def containment_settings() -> str:
    """
    §8's containment configuration, as the JSON string ``settings`` accepts.

    **This string is the whole sandbox configuration, so the caller must leave
    ``ClaudeAgentOptions.sandbox`` at ``None``.** Setting both fields destroys every
    key below. The transport's ``_build_settings_value`` returns ``settings`` verbatim
    when ``sandbox`` is ``None``; when both are given it parses this string and then
    *assigns* -- ``settings_obj["sandbox"] = self._options.sandbox`` -- rather than
    merging, so the typed value replaces this block entire. ``json.dumps`` then
    succeeds, the CLI launches, and nothing warns. The typed ``SandboxSettings`` has
    no slot for ``failIfUnavailable``, ``credentials`` or ``network.strictAllowlist``,
    so the replacement cannot carry the four load-bearing keys even in principle: the
    obvious-looking split -- typed field for the keys that are typed, this string for
    the rest -- is exactly the arrangement that produces a silently unconfined run.

    Four of these keys are load-bearing:

    - ``network.strictAllowlist`` with ``allowedDomains``. Under auto-approved
      ``Bash`` the largest blast radius is not a stolen token but the tree being sent
      somewhere, and ``curl -F @file`` needs no credential. This is the control that
      catches that; the credential denials are an enumeration control aimed at a
      smaller hazard. If only one of these is ever kept, keep this one.

      The installed ``SandboxSettings`` docstring says in bold that filesystem and
      network restrictions are configured via permission rules "not via these sandbox
      settings", and sends the reader to ``WebFetch`` allow/deny rules for network.
      Read as advice about this key it is wrong, because it is about a different
      layer: ``WebFetch`` is a tool the CLI process performs, and that process runs
      *outside* the sandbox, so no ``WebFetch`` rule constrains a ``curl`` inside a
      sandboxed ``Bash`` command. ``strictAllowlist`` governs the sandbox's own
      network namespace, which is where that ``curl`` runs. §8c measured it: the
      out-of-allowlist HTTPS GET returned exit 56 and a ``<sandbox_violations>`` block
      reading ``deny network-outbound example.com:443 (host is not on the allow
      list)``, against ``200`` from the same command in the unsandboxed control arm.
    - ``failIfUnavailable``. On Linux the sandbox needs ``bubblewrap`` and ``socat``;
      without this key a missing dependency makes the CLI warn and run *unsandboxed*,
      and pptmstr never pipes the CLI's stderr into the window, so that warning is
      invisible from the UI.
    - ``allowUnsandboxedCommands: false``. Otherwise a violation lets the model retry
      with ``dangerouslyDisableSandbox``, which routes through the permission flow --
      the same flow this mode has auto-approving ``Bash``. Containment would be a
      one-parameter bypass the model can reach and the gate waves through.
    - ``autoAllowBashIfSandboxed: false``. It **defaults to true**, so the key is set
      rather than omitted: leaving it out enables a CLI-side auto-approve path the
      design never analysed.

    **``credentials.files`` deliberately does not deny ``~/.claude`` wholesale.**
    Briefs written before ``brief.default_root()`` moved to the configuration
    directory are still under ``~/.claude/projects/<slug>/`` and still handed to a
    resumed session (``brief.existing_dir``), so denying the directory blinds that
    session to its own premises. The two narrow files under it
    are the targets. What this buys is bounded and worth stating: the CLI process runs
    outside the sandbox and is already authenticated, so denying the credential file
    stops a ``Bash`` command reading the token -- it does not make the session
    un-credentialed.

    **The directory of every session's records is denied whole** (``denied_records``),
    the session's own among them. What is under it is other sessions' command output,
    the operator's reasons for refusing them and their boards, none of which a
    contained session is given by any tool; and a command's output can hold what lets
    a process be taken for that command's (``commandrun``, on the tag). It is one more
    entry of ``credentials.files`` and not a ``filesystem.denyRead``: upstream documents
    the two as the same restriction, and this is the key whose entries are seen to be
    applied (a contained session's own sandbox lists §8's four as denied, a file as a
    read-only ``/dev/null`` and a directory as an empty ``tmpfs``).

    **The links' conversations are denied whole beside it** (``denied_channels``),
    by the same key and for a stronger reason: no session reads one by path at all.

    A session's own directory is not re-opened inside it. ``filesystem.allowRead`` can
    express that -- upstream documents the narrower path as winning -- but its
    directory is named by the session's id, a new session's id is made by the driver
    after this string is built, and this function takes no parameter for the reason
    the module gives. The cost is that a sandboxed command cannot read the log of the
    session's own command at the path ``read_commands`` names.

    **This bounds a ``Bash`` command and nothing else.** The CLI's ``Read``, ``Grep``
    and ``Glob`` run in the CLI's own process and follow permission rules; upstream
    says in so many words that a ``denyRead`` entry does not stop the ``Read`` tool.
    What stands in front of those is the gate: ``gate.reach.records_read`` takes a
    read of another session's records off the allowlist on every rung, and leaves
    the session's own readable, which this entry does not.

    **There is no ``excludedCommands`` key.** Upstream suggests excluding ``git``
    because ``git merge`` and ``git checkout`` can fail under the sandbox; excluding it
    would remove containment for ``git`` including ``git push``, which is the exact
    egress ``strictAllowlist`` is here to deny. §8b.5 takes the failure instead.

    This configuration cannot protect itself against a CLI too old to recognise its
    keys -- an unrecognised settings key is accepted silently (§8c, arm C). The version
    floor that closes that is a separate control and does not live here.
    """
    settings: dict[str, Any] = {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": False,
            "network": {
                "strictAllowlist": True,
                "allowedDomains": [ALLOWED_DOMAIN],
            },
            "filesystem": {"denyWrite": list(denied_record_writes())},
            "credentials": {
                "files": [
                    {"path": path, "mode": "deny"}
                    for path in (*DENIED_CREDENTIAL_FILES, denied_records(), denied_channels())
                ]
            },
        }
    }
    return json.dumps(settings)


def is_contained(settings: str | None) -> bool:
    """
    Whether a CLI process started with this ``--settings`` string was started with
    a sandbox it cannot run without. The JSON must parse to an object whose
    ``sandbox`` is an object with both ``enabled`` and ``failIfUnavailable`` set to
    ``True``, the keys ``containment_settings`` writes. ``enabled`` alone is not
    enough: without ``failIfUnavailable`` a host missing ``bubblewrap`` or ``socat``
    gets a stderr warning and an unsandboxed process (§8a.2), so the settings would
    claim a sandbox that may not be there. Anything else reads as not contained:
    None, a blank or unparseable string, a JSON value that is not an object, or
    settings with no such sandbox in them.

    The same settings string can carry other keys as well, such as
    ``disableAllHooks`` or ``autoMemoryDirectory``. Settings made only of those are
    not a sandbox, so being present is not enough.

    ``driver.AgentSession.contained`` and ``ui.session_details.is_contained`` both
    ask this, so the guard that refuses a rung and every surface that reports
    containment give one answer. This does not establish that the sandbox works:
    whether the CLI honours the keys is ``app._start_launch``'s version floor and
    §8a.2.
    """
    if not settings:
        return False
    try:
        parsed = json.loads(settings)
    except ValueError:
        return False
    if not isinstance(parsed, dict):
        return False
    block = parsed.get("sandbox")
    return (
        isinstance(block, dict)
        and block.get("enabled") is True
        and block.get("failIfUnavailable") is True
    )
