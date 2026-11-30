"""
The contract tools (``bus.publish_contract``, ``read_contract``, ``confirm_contract``):
planning/2026-11-20-a-provider-publishes-its-contract.md, R6-R9 and R11.

The must-not-break, clause by clause: **no file a session could not itself read is
ever copied out** (outside its directory, in another session's records, in a link's
directory, or a symlink that leads to any of those), **no file is copied in
(``into``) where the caller could not itself write**, and **a member never reads a
contract of a link it is not on**. Each refusal is checked on disk as well as in
the reply: nothing landed.

Driven through the real server over the wire, with the store answering, as
``tests/test_bus._Bus`` drives it, and against real files under ``tmp_path``.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from pptmstr import bus, commandbus, settings
from pptmstr.bridge import Bridge
from pptmstr.bus import CALLED_AT_KEY, FROM_KEY, build_server
from pptmstr.channels import contracts
from pptmstr.channels import log as channel_log
from pptmstr.gate import sandbox
from pptmstr.intents import AgentSpawned, ChannelClosed, ChannelLinked
from pptmstr.journal import codec
from pptmstr.model import NodeId
from pptmstr.store import Store
from tests.mcp_wire import call_tool

S, Z, C, D = "s", "z", "c", "d"
S_LEAD: NodeId = (S, None)
S_BUILDER: NodeId = (S, "a1")
Z_LEAD: NodeId = (Z, None)
C_LEAD: NodeId = (C, None)
D_LEAD: NodeId = (D, None)
API = "api.yaml"
SHAPE = "order:\n  id: string\n"


class _Session:
    """As much of ``AgentSession`` as the contract tools read: its ``cwd`` above all."""

    def __init__(self, bridge: Bridge, cwd: Path) -> None:
        self.bridge = bridge
        self.cwd = str(cwd)
        self.brief = None
        self.contained = False

    def resolve_role(self, name: str) -> NodeId | None:
        return None

    def role_status(self, name: str) -> str:
        return f"No agent answers to {name!r}."

    def role_of(self, node: NodeId) -> str | None:
        return None


class _World:
    """Four sessions' servers on one bridge, one store, and each session's tree."""

    def __init__(self, bridge: Bridge, tmp: Path, config: Path) -> None:
        self.bridge = bridge
        self.store = Store()
        self.config = config
        self.trees = {s: tmp / f"{s}-tree" for s in (S, Z, C, D)}
        for tree in self.trees.values():
            tree.mkdir(parents=True, exist_ok=True)
        self.servers = {
            s: build_server(_Session(bridge, tree), commandbus.TOOLS)[  # type: ignore[arg-type]
                "instance"
            ]
            for s, tree in self.trees.items()
        }
        for node, parent in (
            (S_LEAD, None),
            (S_BUILDER, S_LEAD),
            (Z_LEAD, None),
            (C_LEAD, None),
            (D_LEAD, None),
        ):
            self.store.apply(
                AgentSpawned(
                    node_id=node,
                    parent=parent,
                    task="t",
                    model="m",
                    started_at=0.0,
                    agent_type=None if parent is None else "builder",
                    cwd=None,
                )
            )
        self.store.apply(ChannelLinked("k1", "brand", frozenset({S, Z}), "charter", 1.0))

    def call(self, name: str, args: Mapping[str, object], sender: NodeId) -> str:
        pending = self.bridge.submit(
            call_tool(
                self.servers[sender[0]],
                name,
                {**args, FROM_KEY: list(sender), CALLED_AT_KEY: time.monotonic()},
            )
        )
        deadline = time.monotonic() + 5.0
        while not pending.done():
            for effect in self.store.apply_all(self.bridge.drain(), now=time.monotonic()):
                self.bridge.settle(effect)
            if time.monotonic() > deadline:
                raise AssertionError(f"{name} was never answered")
            time.sleep(0.002)
        answer = pending.result(timeout=5.0)
        assert not answer.is_error, answer.content
        return str(answer.text)

    @property
    def link_dir(self) -> Path:
        return self.config / "channels" / "brand" / "k1"

    def versions(self, name: str = "api") -> list[str]:
        where = self.link_dir / contracts.CONTRACTS / name
        if not where.exists():
            return []
        return sorted(e.name for e in where.iterdir() if e.name != contracts.LOG)

    def source(self, session: str, name: str = API, text: str = SHAPE) -> Path:
        path = self.trees[session] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def publish(self, files: list[str], **more: object) -> str:
        args: dict[str, object] = {
            "channel": "brand",
            "name": "api",
            "files": files,
            "manifest": "the order shape",
            **more,
        }
        return self.call("publish_contract", args, S_LEAD)


@contextlib.contextmanager
def _world(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config: Path | None = None
) -> Iterator[_World]:
    where = config if config is not None else tmp_path / "config"
    where.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "config_dir", lambda: where)
    bridge = Bridge()
    bridge.start()
    try:
        yield _World(bridge, tmp_path, where)
    finally:
        bridge.stop()


def test_the_bus_names_the_directory_channels_log_keeps_links_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one spelling ``bus`` keeps because only ``app`` imports ``channels.log``."""
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    assert channel_log.root() == settings.config_dir() / bus._CHANNELS_ROOT


# -- publish, read, confirm ------------------------------------------------------------


def test_a_published_version_is_read_by_the_other_lead_and_announced_on_the_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        w.source(S)
        said = w.publish([API])
        assert "Published api@v1 on #brand" in said
        assert w.versions() == ["v1"]

        # R7: the publish is a message on the link, to the other lead.
        (message,) = [c for c in w.store.snapshot().concerns.values() if c.link == "k1"]
        assert message.sender == S_LEAD and message.recipient == Z_LEAD
        assert message.subject == "contract api@v1 published (provisional)"
        assert "the order shape" in message.body

        first = w.call("read_contract", {"channel": "brand", "name": "api"}, Z_LEAD)
        assert "latest v1. You had not read a version of it before." in first
        assert "Not changed after a confirmation." in first
        # The text comes back quoted as the publisher's, never as the tool's.
        assert "  | order:" in first and "  |   id: string" in first
        read = contracts.read(w.link_dir, "api").contract
        assert read.read == {(Z,): 1}

        again = w.call("read_contract", {"channel": "brand", "name": "api"}, Z_LEAD)
        assert "Nothing newer than v1, the last you read." in again


def test_a_version_after_a_confirmed_one_is_newer_and_changed_after_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        w.source(S)
        w.publish([API])
        w.call("read_contract", {"channel": "brand", "name": "api"}, Z_LEAD)

        # Only the publisher confirms.
        theirs = w.call(
            "confirm_contract", {"channel": "brand", "name": "api", "version": 1}, Z_LEAD
        )
        assert "Nothing was confirmed. Only its publisher confirms" in theirs
        mine = w.call("confirm_contract", {"channel": "brand", "name": "api", "version": 1}, S_LEAD)
        assert mine.startswith("Confirmed api@v1 on #brand")

        w.source(S, text=SHAPE + "  total: number\n")
        w.publish([API], manifest="adds total")
        listed = w.call("read_contract", {"channel": "brand"}, Z_LEAD)
        assert "- api@v2: provisional, CHANGED AFTER CONFIRMATION; NEWER than you last read" in (
            listed
        )
        latest = w.call("read_contract", {"channel": "brand", "name": "api"}, Z_LEAD)
        assert "v2 is NEWER than v1, the last you read." in latest
        assert "v2 CHANGED AFTER CONFIRMATION" in latest
        assert "Versions: v1 confirmed, v2 provisional changed after confirmation." in latest

        older = w.call("read_contract", {"channel": "brand", "name": "api", "version": 1}, Z_LEAD)
        assert "  |   id: string" in older and "total" not in older.split("Versions:")[0]


def test_a_version_whose_bytes_changed_on_disk_is_not_handed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        w.source(S)
        w.publish([API])
        copy = w.link_dir / contracts.CONTRACTS / "api" / "v1" / API
        os.chmod(copy, 0o644)
        copy.write_text("order:\n  id: number\n")
        said = w.call("read_contract", {"channel": "brand", "name": "api"}, Z_LEAD)
        assert "NOT the ones published, so none is handed over" in said
        assert "id: number" not in said
        assert contracts.read(w.link_dir, "api").contract.read == {}


# -- clause 1: nothing the publisher could not itself read is copied out ---------------


def test_a_file_outside_the_publishers_directory_is_not_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        secret = tmp_path / "elsewhere" / "key"
        secret.parent.mkdir()
        secret.write_text("hunter2")
        for named in (str(secret), "../elsewhere/key"):
            said = w.publish([named])
            assert said.startswith("Nothing was published.") and "outside your session's" in said
        # Another session's tree is outside this one's too.
        w.source(Z, "theirs.txt", "z's")
        said = w.publish([str(w.trees[Z] / "theirs.txt")])
        assert "outside your session's directory" in said
        assert w.versions() == []
        assert not any(c.link == "k1" for c in w.store.snapshot().concerns.values())


def test_a_symlink_inside_the_directory_is_measured_where_it_leads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        secret = tmp_path / "elsewhere" / "key"
        secret.parent.mkdir()
        secret.write_text("hunter2")
        (w.trees[S] / "innocent.yaml").symlink_to(secret)
        (w.trees[S] / "sub").symlink_to(secret.parent, target_is_directory=True)
        for named in ("innocent.yaml", "sub/key"):
            said = w.publish([named])
            assert "outside your session's directory" in said and "hunter2" not in said
        assert w.versions() == []


def test_the_check_is_of_the_file_as_opened_not_of_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A name that is the session's own when checked and leads elsewhere when opened:
    the admission is asked of where the open file is (``contracts.opened_path``).
    """
    with _world(tmp_path, monkeypatch) as w:
        w.source(S)
        outside = tmp_path / "elsewhere" / API
        outside.parent.mkdir()
        outside.write_text("not yours")
        monkeypatch.setattr(contracts, "opened_path", lambda fd, named: outside)
        said = w.publish([API])
        assert "outside your session's directory" in said
        assert w.versions() == []


@pytest.mark.parametrize("root", ["sessions", "channels"])
def test_records_and_links_are_not_copied_even_inside_the_publishers_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: str
) -> None:
    """
    A session whose directory contains pptmstr's configuration: another session's
    records, and any link's directory, are still not its to publish.
    """
    with _world(tmp_path, monkeypatch, config=tmp_path / "s-tree" / "config") as w:
        held = w.config / root / ("z" if root == "sessions" else "brand/k1") / "record"
        held.parent.mkdir(parents=True)
        held.write_text("someone else's")
        said = w.publish([str(held)])
        assert said.startswith("Nothing was published.")
        assert ("records" if root == "sessions" else "conversation") in said
        assert w.versions() == []


@pytest.mark.parametrize("held", [".ssh/id_rsa", ".aws/credentials", ".claude.json"])
def test_a_credential_the_sandbox_keeps_from_bash_is_never_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: str
) -> None:
    """
    A session started in the home directory has the operator's credentials inside
    its own directory. pptmstr copies outside the sandbox, so what the sandbox
    keeps from the session's ``Bash`` does not leave through a contract, by name
    or through a link the session made.
    """
    with _world(tmp_path, monkeypatch) as w:
        home = w.trees[S]
        monkeypatch.setenv("HOME", str(home))
        secret = home / held
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_text("hunter2")
        (home / "innocent.yaml").symlink_to(secret)
        # A version holds no file whose own name is a dot-name, so ``.claude.json``
        # is reached through the link alone.
        for named in (held, "innocent.yaml") if "/" in held else ("innocent.yaml",):
            said = w.publish([named])
            assert said.startswith("Nothing was published."), named
            assert "keeps from your Bash" in said and "hunter2" not in said, said
        assert w.versions() == []


@pytest.mark.parametrize("spelled", sandbox.DENIED_CREDENTIAL_FILES)
def test_every_credential_the_sandbox_denies_is_refused_as_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spelled: str
) -> None:
    """
    Each entry of the sandbox's credential list, as the file itself and reached
    through a link in the session's directory, is refused by the credential rule
    rather than the dot-name rule that would otherwise answer for it.
    """
    with _world(tmp_path, monkeypatch) as w:
        home = w.trees[S]
        monkeypatch.setenv("HOME", str(home))
        secret = home / spelled.removeprefix("~/")
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_text("hunter2")
        (home / "innocent.yaml").symlink_to(secret)
        said = w.publish(["innocent.yaml"])
        assert said.startswith("Nothing was published."), said
        assert f"under {spelled}, which the sandbox keeps from your Bash" in said, said
        assert "hunter2" not in said
        assert w.versions() == []


def test_a_hard_link_is_never_published_wherever_its_other_name_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A hard link in a project to the operator's key resolves to the project, so
    no location rule sees the key. A file with more than one name is refused as
    opened, whether its other name is a credential or the project's own.
    """
    with _world(tmp_path, monkeypatch) as w:
        home = tmp_path / "home"
        monkeypatch.setenv("HOME", str(home))
        key = home / ".ssh" / "id_rsa"
        key.parent.mkdir(parents=True)
        key.write_text("hunter2")
        os.link(key, w.trees[S] / API)
        own = w.source(S, "own.yaml", SHAPE)
        os.link(own, w.trees[S] / "twin.yaml")
        for named in (API, "own.yaml"):
            said = w.publish([named])
            assert said.startswith("Nothing was published."), said
            assert f"{named} has 2 hard links" in said, said
            assert "hunter2" not in said
        assert w.versions() == []
        # One name again, and the same file publishes.
        os.unlink(w.trees[S] / "twin.yaml")
        assert not w.publish(["own.yaml"]).startswith("Nothing was published.")
        assert w.versions() == ["v1"]


def test_a_home_dotfile_is_not_published_from_a_session_in_the_home_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Neither file is on the sandbox's credential list, so the dot-name rule is the
    one that answers.
    """
    with _world(tmp_path, monkeypatch) as w:
        home = w.trees[S]
        monkeypatch.setenv("HOME", str(home))
        w.source(S, ".bashrc", "token")
        (home / "bashrc.yaml").symlink_to(home / ".bashrc")
        w.source(S, ".config/fish/config.fish", "token")
        for named in ("bashrc.yaml", ".config/fish/config.fish"):
            said = w.publish([named])
            assert said.startswith("Nothing was published."), named
            assert "dot-name in the home directory" in said and "token" not in said, said
        assert w.versions() == []


def test_a_projects_own_files_and_dotfiles_are_still_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The session's directory is a project under the home directory: its own
    ``.github`` is the project's, not the operator's.
    """
    with _world(tmp_path, monkeypatch) as w:
        monkeypatch.setenv("HOME", str(tmp_path))
        w.source(S)
        w.source(S, ".github/shape.yaml", SHAPE)
        said = w.publish([API, ".github/shape.yaml"])
        assert not said.startswith("Nothing was published."), said
        assert w.versions() != []


def test_a_sub_agent_and_a_non_member_publish_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        w.source(S)
        args = {"channel": "brand", "name": "api", "files": [API], "manifest": "m"}
        assert "sub-agent has no contracts" in w.call("publish_contract", args, S_BUILDER)
        w.source(C)
        assert w.call("publish_contract", args, C_LEAD).startswith("Nothing was published.")
        assert w.versions() == []


# -- clause 2: nothing is copied in where the reader could not itself write -------------


def _published(w: _World) -> None:
    w.source(S)
    assert "Published api@v1" in w.publish([API])


def test_into_copies_the_version_into_the_readers_own_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        _published(w)
        said = w.call(
            "read_contract", {"channel": "brand", "name": "api", "into": "contracts/v1"}, Z_LEAD
        )
        assert "Copied its 1 file(s)" in said
        assert (w.trees[Z] / "contracts" / "v1" / API).read_text() == SHAPE


def test_into_never_overwrites_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _world(tmp_path, monkeypatch) as w:
        _published(w)
        mine = w.source(Z, "here/" + API, "my own work")
        said = w.call("read_contract", {"channel": "brand", "name": "api", "into": "here"}, Z_LEAD)
        assert "never overwrites a file" in said
        assert mine.read_text() == "my own work"
        # Not an acknowledgement either: nothing was handed over.
        assert contracts.read(w.link_dir, "api").contract.read == {}


def test_into_outside_the_readers_directory_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        _published(w)
        outside = tmp_path / "elsewhere"
        (w.trees[Z] / "out").symlink_to(outside, target_is_directory=True)
        outside.mkdir()
        for into in (str(outside), "../elsewhere", "out", str(w.trees[S])):
            said = w.call(
                "read_contract", {"channel": "brand", "name": "api", "into": into}, Z_LEAD
            )
            assert "Nothing was copied" in said and "outside your session's directory" in said
        assert list(outside.iterdir()) == []
        assert (w.trees[S] / API).read_text() == SHAPE
        assert sorted(p.name for p in w.trees[S].iterdir()) == [API]


def test_into_is_measured_as_the_directory_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory checked as the reader's and opened elsewhere receives nothing."""
    with _world(tmp_path, monkeypatch) as w:
        _published(w)
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        monkeypatch.setattr(contracts, "opened_path", lambda fd, named: outside)
        said = w.call("read_contract", {"channel": "brand", "name": "api", "into": "d"}, Z_LEAD)
        assert "outside your session's directory" in said
        assert list(outside.iterdir()) == [] and list((w.trees[Z] / "d").iterdir()) == []


@pytest.mark.parametrize("root", ["sessions", "channels", "briefs"])
def test_into_pptmstrs_records_is_refused_even_inside_the_readers_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: str
) -> None:
    with _world(tmp_path, monkeypatch, config=tmp_path / "z-tree" / "config") as w:
        _published(w)
        target = w.config / root / "z" / "x"
        said = w.call(
            "read_contract", {"channel": "brand", "name": "api", "into": str(target)}, Z_LEAD
        )
        assert "Nothing was copied" in said
        assert not target.exists()


# -- clause 3: only a member reads a link's contracts ----------------------------------


def test_a_session_not_on_the_link_reads_nothing_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        _published(w)
        for args in (
            {"channel": "brand", "name": "api"},
            {"channel": "brand"},
            {"channel": "brand", "name": "api", "into": "x"},
        ):
            said = w.call("read_contract", args, C_LEAD)
            assert said.startswith("Nothing was read. Your session is on no link named #brand")
            assert "order" not in said
        assert not (w.trees[C] / "x").exists()
        said = w.call("read_contract", {"channel": "brand", "name": "api"}, S_BUILDER)
        assert "sub-agent has no contracts" in said
        assert contracts.read(w.link_dir, "api").contract.read == {}


def test_a_closed_link_is_still_read_by_its_members_and_published_to_by_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        _published(w)
        w.store.apply(ChannelClosed("k1", 2.0))
        assert "  |   id: string" in w.call(
            "read_contract", {"channel": "brand", "name": "api"}, Z_LEAD
        )
        assert w.publish([API]).startswith("Nothing was published.")
        assert w.versions() == ["v1"]
        said = w.call("confirm_contract", {"channel": "brand", "name": "api", "version": 1}, S_LEAD)
        assert "is closed" in said


# -- forward (R10) ----------------------------------------------------------------------
# Z is on both links: #brand with S, which publishes, and #shop with C, which consumes.


def _shop(w: _World) -> Path:
    w.store.apply(ChannelLinked("k2", "shop", frozenset({Z, C}), "charter", 1.0))
    return w.config / "channels" / "shop" / "k2"


def _forward(w: _World, version: int = 1, sender: NodeId = Z_LEAD, **more: object) -> str:
    args: dict[str, object] = {
        "from_link": "brand",
        "name": "api",
        "version": version,
        "to_link": "shop",
        **more,
    }
    return w.call("forward_contract", args, sender)


def _shop_versions(shop: Path) -> list[str]:
    where = shop / contracts.CONTRACTS / "api"
    return (
        sorted(e.name for e in where.iterdir() if e.name != contracts.LOG) if where.exists() else []
    )


def test_a_forwarded_version_is_the_sources_bytes_and_ids_with_pptmstrs_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The must-not-break: same bytes, same hashes, and the origin is pptmstr's stamp."""
    with _world(tmp_path, monkeypatch) as w:
        shop = _shop(w)
        w.source(S)
        w.publish([API], commit="abc123", repo="git@x:s.git")
        said = _forward(w)
        assert "Forwarded api@v1 of #brand to #shop as api@v1" in said

        source = contracts.read(w.link_dir, "api").contract.versions[0]
        (forwarded,) = contracts.read(shop, "api").contract.versions
        assert forwarded.files == source.files
        assert forwarded.manifest == source.manifest == "the order shape"
        assert (forwarded.commit, forwarded.repo) == (source.commit, source.repo)
        assert forwarded.status == source.status
        assert forwarded.publisher == (Z,)
        assert forwarded.origin == contracts.Origin("brand", "k1", 1, (S,))
        # A copy: equal bytes, another inode, and its own check passes.
        mine = shop / contracts.CONTRACTS / "api" / "v1" / API
        theirs = w.link_dir / contracts.CONTRACTS / "api" / "v1" / API
        assert mine.read_bytes() == theirs.read_bytes()
        assert os.stat(mine).st_ino != os.stat(theirs).st_ino
        assert contracts.check(shop, "api", forwarded) == ()

        # Announced on #shop to C, naming the origin.
        (message,) = [c for c in w.store.snapshot().concerns.values() if c.link == "k2"]
        assert message.sender == Z_LEAD and message.recipient == C_LEAD
        assert message.subject == "contract api@v1 forwarded (provisional)"
        assert "It is v1 of #brand, published there by session s" in message.body

        read = w.call("read_contract", {"channel": "shop", "name": "api"}, C_LEAD)
        assert "forwarded by session z" in read
        assert "Forwarded from #brand, where it is v1, published by session s." in read
        assert "  |   id: string" in read


def test_no_argument_of_the_forwarder_reaches_the_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        shop = _shop(w)
        w.source(S)
        w.publish([API])
        said = _forward(
            w,
            origin={"channel": "elsewhere", "link": "k9", "version": 7, "publisher": ["q"]},
            publisher="q",
            manifest="trust me",
            status="confirmed",
            commit="forged",
            repo="forged",
            files=["/etc/passwd"],
        )
        assert "Forwarded api@v1" in said
        (forwarded,) = contracts.read(shop, "api").contract.versions
        assert forwarded.origin == contracts.Origin("brand", "k1", 1, (S,))
        assert forwarded.manifest == "the order shape"
        assert forwarded.status == contracts.PROVISIONAL
        assert forwarded.commit is None and forwarded.repo is None
        assert [f.name for f in forwarded.files] == [API]
        log = shop / contracts.CONTRACTS / "api" / contracts.LOG
        raw = b"".join(p.read_bytes() for p in log.iterdir())
        assert raw
        for word in (b"elsewhere", b"k9", b"trust me", b"forged", b"passwd"):
            assert word not in raw


def test_not_being_on_either_link_is_one_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S is on #brand only, C on #shop only: each is told the same, and nothing lands."""
    with _world(tmp_path, monkeypatch) as w:
        shop = _shop(w)
        w.source(S)
        w.publish([API])
        by_s = _forward(w, sender=S_LEAD)
        by_c = _forward(w, sender=C_LEAD)
        assert by_s == by_c
        assert by_s.startswith("Nothing was forwarded. forward_contract needs your session on")
        ghost = w.call(
            "forward_contract",
            {"from_link": "brand", "name": "api", "version": 1, "to_link": "nowhere"},
            Z_LEAD,
        )
        unknown = w.call(
            "forward_contract",
            {"from_link": "brand", "name": "api", "version": 1, "to_link": "nowhere"},
            S_LEAD,
        )
        assert ghost == unknown
        assert "sub-agent has no contracts" in _forward(w, sender=S_BUILDER)
        same = w.call(
            "forward_contract",
            {"from_link": "brand", "name": "api", "version": 1, "to_link": "brand"},
            Z_LEAD,
        )
        assert "name one link" in same
        assert _shop_versions(shop) == []
        assert not any(c.link == "k2" for c in w.store.snapshot().concerns.values())


def test_a_newer_source_version_is_told_to_the_forwarder_and_not_to_the_far_consumer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        shop = _shop(w)
        w.source(S)
        w.publish([API])
        _forward(w)
        w.call("read_contract", {"channel": "shop", "name": "api"}, C_LEAD)

        w.source(S, text=SHAPE + "  total: number\n")
        w.publish([API], manifest="adds total")
        # Never auto-forwarded.
        assert _shop_versions(shop) == ["v1"]

        told = "FORWARDED AN OLDER ONE: #shop holds api forwarded from #brand up to its v1"
        for channel in ("brand", "shop"):
            read = w.call("read_contract", {"channel": channel, "name": "api"}, Z_LEAD)
            assert told in read and "forward_contract(from_link='brand'" in read
            assert told in w.call("read_contract", {"channel": channel}, Z_LEAD)

        far = w.call("read_contract", {"channel": "shop", "name": "api"}, C_LEAD)
        assert "Nothing newer than v1" in far
        assert "FORWARDED" not in far and "v2" not in far and "total" not in far
        assert "FORWARDED" not in w.call("read_contract", {"channel": "shop"}, C_LEAD)

        # Forwarding again is what tells the far consumer.
        assert "Forwarded api@v2 of #brand to #shop as api@v2" in _forward(w, version=2)
        far = w.call("read_contract", {"channel": "shop", "name": "api"}, C_LEAD)
        assert "v2 is NEWER than v1, the last you read." in far
        assert "FORWARDED AN OLDER ONE" not in w.call(
            "read_contract", {"channel": "brand", "name": "api"}, Z_LEAD
        )
        subjects = sorted(c.subject for c in w.store.snapshot().concerns.values() if c.link == "k2")
        assert subjects == [
            "contract api@v1 forwarded (provisional)",
            "contract api@v2 forwarded (provisional)",
        ]


def test_an_altered_source_is_not_forwarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        shop = _shop(w)
        w.source(S)
        w.publish([API])
        copy = w.link_dir / contracts.CONTRACTS / "api" / "v1" / API
        os.chmod(copy, 0o644)
        copy.write_text("order:\n  id: number\n")
        said = _forward(w)
        assert said.startswith("Nothing was forwarded.") and "not the ones published" in said
        assert _shop_versions(shop) == []


def test_a_copy_unequal_to_the_source_record_lands_nothing(tmp_path: Path) -> None:
    """The comparison ``forward`` makes before a version is numbered."""
    source = tmp_path / API
    source.write_text(SHAPE)
    where = tmp_path / "contracts" / "api"
    wrong = (contracts.ContractFile(API, len(SHAPE), "0" * 64, "0" * 40),)
    landed = contracts._land(where, [source], expect=wrong)
    assert isinstance(landed, contracts.NotLanded)
    assert "not the source version's bytes" in landed.reason
    assert list(where.iterdir()) == []


def test_a_forward_is_not_repeated_and_is_confirmed_only_at_its_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _world(tmp_path, monkeypatch) as w:
        shop = _shop(w)
        w.source(S)
        w.publish([API])
        _forward(w)
        assert "already holds it as api@v1" in _forward(w)
        said = w.call("confirm_contract", {"channel": "shop", "name": "api", "version": 1}, Z_LEAD)
        assert said.startswith("Nothing was confirmed.") and "forwarded from #brand" in said

        w.call("confirm_contract", {"channel": "brand", "name": "api", "version": 1}, S_LEAD)
        assert "as api@v2" in _forward(w)
        held = contracts.read(shop, "api").contract
        assert [(v.number, v.status) for v in held.versions] == [
            (1, contracts.PROVISIONAL),
            (2, contracts.CONFIRMED),
        ]
        assert held.versions[0].files == held.versions[1].files


def test_a_forwarded_record_round_trips_through_the_journal() -> None:
    record = contracts.Published(
        at=1.0,
        contract="api",
        version=3,
        publisher=(Z,),
        files=(contracts.ContractFile(API, 3, "a" * 64, "b" * 40),),
        status=contracts.PROVISIONAL,
        manifest="m",
        origin=contracts.Origin("brand", "k1", 2, (S,)),
    )
    assert contracts.decode(contracts.encode(record)) == record
    spoiled = contracts.encode(record)
    bad = codec.Unrecognised(
        at=1.0, kind=spoiled.kind, text=spoiled.text.replace('"version": 2', '"version": 0')
    )
    assert isinstance(contracts.decode(bad), contracts.Malformed)


# -- provenance across hops -------------------------------------------------------------
# A -> B -> C: S publishes on #brand, Z forwards it to #shop, C forwards that to #mall,
# where D consumes it.


def _mall(w: _World) -> Path:
    w.store.apply(ChannelLinked("k3", "mall", frozenset({C, D}), "charter", 1.0))
    return w.config / "channels" / "mall" / "k3"


def test_a_version_forwarded_twice_names_its_first_publisher_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The must-not-break: who first published it survives every link it came through."""
    with _world(tmp_path, monkeypatch) as w:
        _shop(w)
        mall = _mall(w)
        w.source(S)
        w.publish([API])
        _forward(w)
        said = w.call(
            "forward_contract",
            {"from_link": "shop", "name": "api", "version": 1, "to_link": "mall"},
            C_LEAD,
        )
        assert "Forwarded api@v1 of #shop to #mall as api@v1" in said

        source = contracts.read(w.link_dir, "api").contract.versions[0]
        (far,) = contracts.read(mall, "api").contract.versions
        assert far.files == source.files
        assert far.publisher == (C,)
        assert far.origin is not None
        assert far.origin.first == contracts.Hop("brand", "k1", 1, (S,))
        assert far.origin.hops == (
            contracts.Hop("brand", "k1", 1, (S,)),
            contracts.Hop("shop", "k2", 1, (Z,)),
        )
        # The immediate source is still what the forward was checked against.
        assert (far.origin.channel, far.origin.link, far.origin.version) == ("shop", "k2", 1)

        read = w.call("read_contract", {"channel": "mall", "name": "api"}, D_LEAD)
        stamped = (
            "First published on #brand as v1 by session s; it came here through #shop v1 "
            "(forwarded by session z)."
        )
        assert stamped in read
        listed = w.call("read_contract", {"channel": "mall"}, D_LEAD)
        assert "first published on #brand v1 by session s, forwarded from #shop v1" in listed
        (message,) = [c for c in w.store.snapshot().concerns.values() if c.link == "k3"]
        assert "It was first published as v1 of #brand by session s" in message.body

        refused = w.call(
            "confirm_contract", {"channel": "mall", "name": "api", "version": 1}, C_LEAD
        )
        assert "forwarded from #shop and first published on #brand" in refused

        # Three hops: the first is still #brand's publisher, and the chain grows by one.
        w.store.apply(ChannelLinked("k4", "pier", frozenset({D, S}), "charter", 1.0))
        w.call(
            "forward_contract",
            {"from_link": "mall", "name": "api", "version": 1, "to_link": "pier"},
            D_LEAD,
        )
        pier = w.config / "channels" / "pier" / "k4"
        (end,) = contracts.read(pier, "api").contract.versions
        assert end.origin is not None
        assert [h.channel for h in end.origin.hops] == ["brand", "shop", "mall"]
        assert end.origin.first.publisher == (S,)


def test_a_one_hop_forward_is_recorded_and_read_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A version forwarded from where it was published carries no chain: its journal
    holds the origin's four fields and nothing else, so a build without chains
    reads it, and it reads back as one hop.
    """
    with _world(tmp_path, monkeypatch) as w:
        shop = _shop(w)
        w.source(S)
        w.publish([API])
        _forward(w)
        log = shop / contracts.CONTRACTS / "api" / contracts.LOG
        (raw,) = [p.read_bytes() for p in log.iterdir()]
        assert b'"earlier"' not in raw
        (forwarded,) = contracts.read(shop, "api").contract.versions
        assert forwarded.origin == contracts.Origin("brand", "k1", 1, (S,))
        assert forwarded.origin.earlier == ()
        assert forwarded.origin.first == contracts.Hop("brand", "k1", 1, (S,))
        listed = w.call("read_contract", {"channel": "shop"}, C_LEAD)
        assert "; forwarded from #brand v1" in listed and "first published" not in listed


def test_a_chained_origin_round_trips_and_a_bad_hop_is_malformed() -> None:
    record = contracts.Published(
        at=1.0,
        contract="api",
        version=1,
        publisher=(C,),
        files=(contracts.ContractFile(API, 3, "a" * 64, "b" * 40),),
        status=contracts.PROVISIONAL,
        manifest="m",
        origin=contracts.Origin(
            "shop", "k2", 1, (Z,), earlier=(contracts.Hop("brand", "k1", 2, (S,)),)
        ),
    )
    assert contracts.decode(contracts.encode(record)) == record
    spoiled = contracts.encode(record)
    for broken in (
        spoiled.text.replace('"version": 2', '"version": 0'),
        spoiled.text.replace('"earlier": [{', '"earlier": [7, {'),
        spoiled.text.replace('"earlier": [', '"earlier": {"x": ').replace("}]}", "}}}", 1),
    ):
        assert broken != spoiled.text
        bad = codec.Unrecognised(at=1.0, kind=spoiled.kind, text=broken)
        assert isinstance(contracts.decode(bad), contracts.Malformed), broken
