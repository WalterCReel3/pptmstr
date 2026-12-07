"""
The operator's directory trust store (``pptmstr.trust``): what it trusts, what it
refuses to read, how it is written, and that no session can write it.

Every test runs against a home and a configuration directory under its own
``tmp_path`` (the ``_home`` fixture), so none reads or writes the operator's real
``~/.config/pptmstr/trust.json``. The one test of the real path rule is marked
``real_config_dir`` and reads paths only.
"""

from __future__ import annotations

import asyncio
import json
import os
import posixpath
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from claude_agent_sdk import HookContext
from claude_agent_sdk.types import PreToolUseHookInput

from pptmstr import ondisk, settings, trust
from pptmstr.bridge import Bridge
from pptmstr.driver import AgentSession
from pptmstr.gate.classify import classify, trust_written
from pptmstr.gate.policy import Disposition, Policy
from pptmstr.gate.sandbox import containment_settings, denied_record_writes, denied_trust

EVERY_RUNG = pytest.mark.parametrize("policy", list(Policy))
WRITE_TOOLS = pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
SANDBOX = '{"sandbox": {"enabled": true, "failIfUnavailable": true}}'


@pytest.fixture(autouse=True)
def _home(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    A home under ``tmp_path`` with the configuration directory at its default
    place inside it, so ``~`` and a session started in the home both reach the
    store as they would for the operator.
    """
    home = tmp_path / "home"
    if request.node.get_closest_marker("real_config_dir") is not None:
        return home
    config = home / ".config" / settings.APP_NAME
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    return home


def _directory(tmp_path: Path, name: str = "work") -> Path:
    path = tmp_path / name
    path.mkdir(parents=True)
    return path


def _store_holding(document: Any) -> Path:
    """
    The store, written by hand with ``document`` as its JSON.
    """
    path = trust.store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _valid(directory: Path) -> dict[str, Any]:
    """
    A version-1 store trusting ``directory``, as a document to spoil.
    """
    return {
        "version": 1,
        "directories": {
            os.path.realpath(directory): {"trusted_at": "2026-12-06T00:00:00+00:00", "shown": "s"}
        },
    }


def test_the_store_is_under_this_tests_own_directory(_home: Path, tmp_path: Path) -> None:
    assert trust.store_path() == _home / ".config" / "pptmstr" / "trust.json"
    assert trust.store_path().is_relative_to(tmp_path)


# -- round trip ---------------------------------------------------------------------


def test_a_granted_directory_is_trusted_and_the_file_says_what_was_shown(tmp_path: Path) -> None:
    work = _directory(tmp_path)
    assert not trust.is_trusted(work)
    before = datetime.now(UTC).replace(microsecond=0)
    trust.grant(work, "repos below: a, b; pptmstr's own checkout: none")
    after = datetime.now(UTC)

    assert trust.is_trusted(work)
    assert trust.is_trusted(str(work))
    document = json.loads(trust.store_path().read_text(encoding="utf-8"))
    assert set(document) == {"version", "directories"}
    assert document["version"] == 1
    assert list(document["directories"]) == [os.path.realpath(work)]
    entry = document["directories"][os.path.realpath(work)]
    assert set(entry) == {"trusted_at", "shown"}
    assert entry["shown"] == "repos below: a, b; pptmstr's own checkout: none"
    at = datetime.fromisoformat(entry["trusted_at"])
    assert at.utcoffset() == timedelta(0)
    assert before <= at <= after
    assert trust.load() == {
        os.path.realpath(work): trust.Trust(entry["trusted_at"], entry["shown"])
    }


def test_a_second_grant_keeps_the_first_and_a_regrant_keeps_the_newer_summary(
    tmp_path: Path,
) -> None:
    one, two = _directory(tmp_path, "one"), _directory(tmp_path, "two")
    trust.grant(one, "first")
    trust.grant(two, "second")
    trust.grant(one, "first, again")
    assert trust.is_trusted(one) and trust.is_trusted(two)
    assert trust.load()[os.path.realpath(one)].shown == "first, again"
    assert trust.load()[os.path.realpath(two)].shown == "second"


def test_a_directory_not_granted_is_not_trusted_and_neither_is_one_below_a_trusted_one(
    tmp_path: Path,
) -> None:
    """
    Exactly the directory: one below a trusted directory is asked about on its own
    (the module's docstring says why).
    """
    work = _directory(tmp_path)
    below = _directory(work, "below")
    trust.grant(work, "s")
    assert not trust.is_trusted(_directory(tmp_path, "elsewhere"))
    assert not trust.is_trusted(below)
    assert not trust.is_trusted(tmp_path)


def test_a_directory_whose_name_is_not_utf8_round_trips(tmp_path: Path) -> None:
    work = tmp_path / os.fsdecode(b"not-utf8-\xff")
    work.mkdir()
    trust.grant(work, "s")
    assert trust.is_trusted(work)
    assert trust.store_path().read_bytes().isascii()


# -- realpath keying ----------------------------------------------------------------


def test_a_symlink_to_a_trusted_directory_is_trusted(tmp_path: Path) -> None:
    work = _directory(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(work)
    trust.grant(work, "s")
    assert trust.is_trusted(link)
    assert trust.is_trusted(link / "." / ".." / "link")


def test_a_grant_through_a_symlink_is_keyed_on_where_it_leads(tmp_path: Path) -> None:
    work = _directory(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(work)
    trust.grant(link, "s")
    assert list(trust.load()) == [os.path.realpath(work)]
    assert trust.is_trusted(work)


def test_a_trusted_links_new_target_is_not_trusted(tmp_path: Path) -> None:
    first, second = _directory(tmp_path, "first"), _directory(tmp_path, "second")
    link = tmp_path / "link"
    link.symlink_to(first)
    trust.grant(link, "s")
    link.unlink()
    link.symlink_to(second)
    assert not trust.is_trusted(link)
    assert trust.is_trusted(first)


def test_a_trusted_directory_moved_is_not_trusted_at_its_new_place(tmp_path: Path) -> None:
    work = _directory(tmp_path)
    trust.grant(work, "s")
    moved = tmp_path / "moved"
    work.rename(moved)
    assert not trust.is_trusted(moved)


def test_is_trusted_never_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    assert not trust.is_trusted(loop)
    assert not trust.is_trusted(str(tmp_path) + "/a\0b")
    assert not trust.is_trusted(tmp_path / "absent")
    monkeypatch.chdir(tmp_path)
    work = _directory(tmp_path)
    trust.grant("work", "s")
    assert trust.is_trusted("work") and trust.is_trusted(work)


# -- a store that says nothing plainly trusts nothing -----------------------------------


def _spoiled(directory: Path) -> dict[str, Any]:
    """
    Each way the store can be there and not be a version-1 store, by name.
    """
    real = os.path.realpath(directory)
    good = _valid(directory)
    return {
        "version 2": {**good, "version": 2},
        "version as a string": {**good, "version": "1"},
        "version true": {**good, "version": True},
        "version 1.0": {**good, "version": 1.0},
        "no version": {"directories": good["directories"]},
        "directories a list": {"version": 1, "directories": [real]},
        "an entry that is not an object": {"version": 1, "directories": {real: True}},
        "an entry with no summary": {
            "version": 1,
            "directories": {real: {"trusted_at": "2026-12-06T00:00:00+00:00"}},
        },
        "a time that is not a string": {
            "version": 1,
            "directories": {real: {"trusted_at": 0, "shown": "s"}},
        },
        "a list at the top": [good],
    }


@pytest.mark.parametrize(
    "spoil",
    [
        "version 2",
        "version as a string",
        "version true",
        "version 1.0",
        "no version",
        "directories a list",
        "an entry that is not an object",
        "an entry with no summary",
        "a time that is not a string",
        "a list at the top",
    ],
)
def test_a_store_of_another_shape_or_version_trusts_nothing(spoil: str, tmp_path: Path) -> None:
    work = _directory(tmp_path)
    _store_holding(_valid(work))
    assert trust.is_trusted(work), "the unspoiled store must trust it, or this proves nothing"
    _store_holding(_spoiled(work)[spoil])
    assert trust.load() == {}
    assert not trust.is_trusted(work)


@pytest.mark.parametrize(
    "spoil",
    ["truncated", "not utf-8", "empty", "nested past the recursion limit", "over the size limit"],
)
def test_a_store_that_is_not_json_trusts_nothing(spoil: str, tmp_path: Path) -> None:
    work = _directory(tmp_path)
    good = json.dumps(_valid(work)).encode()
    data = {
        "truncated": good[: len(good) // 2],
        "not utf-8": b"\xff\xfe\x00" + good,
        "empty": b"",
        "nested past the recursion limit": b"[" * 100_000 + b"]" * 100_000,
        "over the size limit": good + b" " * trust.MAX_FILE_BYTES,
    }[spoil]
    path = trust.store_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    assert trust.load() == {}
    assert not trust.is_trusted(work)


def test_a_missing_store_or_configuration_directory_trusts_nothing(tmp_path: Path) -> None:
    work = _directory(tmp_path)
    assert not trust.store_path().parent.exists()
    assert trust.load() == {}
    assert not trust.is_trusted(work)
    trust.store_path().parent.mkdir(parents=True)
    assert trust.load() == {}


def test_a_link_at_the_stores_name_trusts_nothing_even_to_a_valid_store(tmp_path: Path) -> None:
    """
    What the link leads to may be somewhere a session writes, which the sandbox's
    and the gate's denials of the store's own name do not cover.
    """
    work = _directory(tmp_path)
    elsewhere = tmp_path / "writable-by-a-session" / "trust.json"
    elsewhere.parent.mkdir()
    elsewhere.write_text(json.dumps(_valid(work)), encoding="utf-8")
    trust.store_path().parent.mkdir(parents=True)
    trust.store_path().symlink_to(elsewhere)
    assert trust.load() == {}
    assert not trust.is_trusted(work)


def test_a_directory_at_the_stores_name_trusts_nothing(tmp_path: Path) -> None:
    trust.store_path().mkdir(parents=True)
    assert trust.load() == {}
    assert not trust.is_trusted(_directory(tmp_path))


def test_an_unreadable_store_trusts_nothing(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads a file whatever its mode")
    work = _directory(tmp_path)
    path = _store_holding(_valid(work))
    path.chmod(0)
    try:
        assert trust.load() == {}
        assert not trust.is_trusted(work)
    finally:
        path.chmod(0o600)


def test_load_does_not_raise_when_the_configuration_directory_cannot_be_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def nowhere() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(settings, "config_dir", nowhere)
    assert trust.load() == {}
    assert not trust.is_trusted("/")


# -- writing -------------------------------------------------------------------------


@pytest.mark.parametrize("spoil", ["version 2", "an entry with no summary"])
def test_a_grant_does_not_write_over_a_store_it_cannot_read(spoil: str, tmp_path: Path) -> None:
    """
    It may be the operator's hand edit or a newer pptmstr's file, and either holds
    trust that writing a fresh store would erase. The refusal names the file.
    """
    work, other = _directory(tmp_path), _directory(tmp_path, "other")
    path = _store_holding(_spoiled(work)[spoil])
    before = path.read_bytes()
    with pytest.raises(OSError) as refused:
        trust.grant(other, "s")
    assert str(path) in str(refused.value)
    assert "Fix or delete it" in str(refused.value)
    assert path.read_bytes() == before
    assert not trust.is_trusted(other)


def test_a_grant_does_not_replace_a_link_at_the_stores_name(tmp_path: Path) -> None:
    work = _directory(tmp_path)
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("{}", encoding="utf-8")
    trust.store_path().parent.mkdir(parents=True)
    trust.store_path().symlink_to(elsewhere)
    with pytest.raises(OSError):
        trust.grant(work, "s")
    assert trust.store_path().is_symlink()
    assert elsewhere.read_text(encoding="utf-8") == "{}"


def test_a_grant_stages_in_the_stores_directory_and_renames_over_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = _directory(tmp_path)
    renamed: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def watched(src: Any, dst: Any) -> None:
        renamed.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", watched)
    trust.grant(work, "s")
    trust.grant(_directory(tmp_path, "other"), "s")
    assert [dst for _, dst in renamed] == [trust.store_path()] * 2
    for src, dst in renamed:
        assert src.parent == dst.parent
        assert src.name.startswith(ondisk.TEMP_PREFIX)
    assert os.listdir(trust.store_path().parent) == [trust.FILE_NAME]


def test_a_grant_whose_rename_fails_leaves_the_old_store_whole_and_no_staged_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, other = _directory(tmp_path), _directory(tmp_path, "other")
    trust.grant(work, "s")
    before = trust.store_path().read_bytes()

    def fails(src: Any, dst: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", fails)
    with pytest.raises(OSError):
        trust.grant(other, "s")
    assert trust.store_path().read_bytes() == before
    assert os.listdir(trust.store_path().parent) == [trust.FILE_NAME]
    assert trust.is_trusted(work) and not trust.is_trusted(other)


def test_a_grant_flushes_the_store_to_the_device_before_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd: int) -> None:
        order.append("fsync")
        real_fsync(fd)

    def replace(src: Any, dst: Any) -> None:
        order.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    trust.grant(_directory(tmp_path), "s")
    assert order == ["fsync", "replace"]


@pytest.mark.parametrize("what", ["a file", "nothing", "a NUL in the name"])
def test_a_grant_of_what_is_not_a_directory_is_refused_and_writes_nothing(
    what: str, tmp_path: Path
) -> None:
    targets: dict[str, str | Path] = {
        "a file": tmp_path / "file.txt",
        "nothing": tmp_path / "absent",
        "a NUL in the name": str(tmp_path) + "/a\0b",
    }
    target = targets[what]
    if what == "a file":
        Path(target).write_text("x", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        trust.grant(target, "s")
    assert not trust.store_path().exists()


def test_a_grant_whose_summary_is_not_text_is_refused_and_writes_nothing(tmp_path: Path) -> None:
    """
    A summary that is not a string would write a store ``load`` then refuses whole.
    """
    with pytest.raises(TypeError):
        trust.grant(_directory(tmp_path), None)  # type: ignore[arg-type]
    assert not trust.store_path().exists()


# -- the core ------------------------------------------------------------------------


def test_the_core_decides_from_the_mapping_alone() -> None:
    entry = trust.Trust("2026-12-06T00:00:00+00:00", "s")
    assert trust.trusts({"/a": entry}, "/a")
    assert not trust.trusts({"/a": entry}, "/a/b")
    assert not trust.trusts({"/a": entry}, "/")
    assert not trust.trusts({}, "/a")


def test_granted_returns_a_new_mapping_and_records_the_time_in_utc() -> None:
    held = {"/a": trust.Trust("2026-12-06T00:00:00+00:00", "s")}
    eastern = timezone(timedelta(hours=-5))
    after = trust.granted(held, "/b", "t", datetime(2026, 12, 6, 21, 0, 5, 123, tzinfo=eastern))
    assert list(held) == ["/a"]
    assert after["/b"] == trust.Trust("2026-12-07T02:00:05+00:00", "t")
    assert trust.parsed(trust.encoded(after)) == after


# -- no session writes it --------------------------------------------------------------


def _args(tool: str, target: str | Path) -> dict[str, Any]:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    args: dict[str, Any] = {key: str(target), "content": "{}"}
    if tool == "Edit":
        args |= {"old_string": "a", "new_string": "b"}
    return args


def _spellings(home: Path) -> list[str]:
    """
    The store, named every way a call can name it from a session in ``home``.
    ``far/..`` leads to ``far``'s target's parent and reads as ``home``; a tool
    that folds ``..`` before it opens writes the store.
    """
    (home / "cfg").symlink_to(home / ".config" / "pptmstr")
    (home / "sub").mkdir()
    deep = home.parent / "far" / "deep"
    deep.mkdir(parents=True)
    (home / "far").symlink_to(deep)
    return [
        str(trust.store_path()),
        ".config/pptmstr/trust.json",
        "~/.config/pptmstr/trust.json",
        "sub/../.config/pptmstr/trust.json",
        "far/../.config/pptmstr/trust.json",
        "cfg/trust.json",
        f"  {trust.store_path()} ",
        ".config/pptmstr/TRUST.JSON",
        ".config/pptmstr/truſt.json",
    ]


@EVERY_RUNG
@WRITE_TOOLS
@pytest.mark.parametrize("exists", [True, False])
def test_every_rung_refuses_every_write_tool_the_store_under_every_spelling(
    policy: Policy, tool: str, exists: bool, _home: Path, tmp_path: Path
) -> None:
    """
    A session started in the home has the configuration directory inside its
    region, which is where a write would otherwise be auto-approved under
    ``AUTONOMOUS`` and parked for the operator below it.
    """
    trust.store_path().parent.mkdir(parents=True)
    if exists:
        trust.grant(_directory(tmp_path), "s")
    for spelled in _spellings(_home):
        assert classify(tool, _args(tool, spelled), policy, cwd=str(_home)) is (
            Disposition.DENY
        ), spelled


@EVERY_RUNG
def test_the_store_is_refused_from_a_session_anywhere(policy: Policy, tmp_path: Path) -> None:
    work = _directory(tmp_path)
    for tool in ("Write", "Edit"):
        assert classify(tool, _args(tool, trust.store_path()), policy, cwd=str(work)) is (
            Disposition.DENY
        )


@EVERY_RUNG
@pytest.mark.parametrize("exists", [True, False])
def test_the_store_is_refused_where_a_linked_configuration_directory_leads(
    policy: Policy, exists: bool, _home: Path, tmp_path: Path
) -> None:
    """
    The configuration directory, or the directory above it, is a link (a
    dotfiles checkout, say): the store's real place is refused as its spelled one
    is, whether or not the store or the directory exists yet.
    """
    real = tmp_path / "dotfiles" / "config"
    real.mkdir(parents=True)
    (_home / ".config").symlink_to(real)
    if exists:
        trust.grant(_directory(tmp_path), "s")
    for target in (real / "pptmstr" / "trust.json", trust.store_path()):
        assert classify("Write", _args("Write", target), policy, cwd=str(tmp_path)) is (
            Disposition.DENY
        ), target


@EVERY_RUNG
def test_a_link_at_the_stores_name_is_refused_as_a_target_too(
    policy: Policy, _home: Path, tmp_path: Path
) -> None:
    """
    Judged where the name reads as well as where it leads: a write through it
    would change what the link points at, and the store's name is still the one
    being written.
    """
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("{}", encoding="utf-8")
    trust.store_path().parent.mkdir(parents=True)
    trust.store_path().symlink_to(elsewhere)
    assert classify("Write", _args("Write", trust.store_path()), policy, cwd=str(_home)) is (
        Disposition.DENY
    )


@EVERY_RUNG
def test_a_hard_link_to_the_store_is_refused_as_a_target(
    policy: Policy, _home: Path, tmp_path: Path
) -> None:
    """
    A tool that writes a file in place through another name writes the store.
    """
    trust.grant(_directory(tmp_path), "s")
    other = tmp_path / "other-name.json"
    os.link(trust.store_path(), other)
    assert classify("Write", _args("Write", other), policy, cwd=str(tmp_path)) is (Disposition.DENY)


def test_the_refusal_names_the_store_and_who_trusts_a_directory(_home: Path) -> None:
    said = trust_written("Write", _args("Write", trust.store_path()), cwd=str(_home))
    assert said is not None
    assert str(trust.store_path()) in said
    assert "directory trust store" in said
    assert "Only the operator trusts a directory" in said


def test_the_store_stays_readable_and_its_neighbours_are_not_it(
    _home: Path, tmp_path: Path
) -> None:
    trust.grant(_directory(tmp_path), "s")
    store = trust.store_path()
    assert classify("Read", {"file_path": str(store)}, Policy.STRICT, cwd=str(_home)) is (
        Disposition.AUTO_APPROVE
    )
    assert trust_written("Read", {"file_path": str(store)}, cwd=str(_home)) is None
    for elsewhere in (
        store.parent / "trust.json.bak",
        store.parent / "trust",
        tmp_path / "trust.json",
        _home / "trust.json",
    ):
        assert trust_written("Write", _args("Write", elsewhere), cwd=str(_home)) is None, elsewhere
    assert trust_written("Write", {"content": ""}, cwd=str(_home)) is None


def _gate_input(tool_name: str, tool_input: dict[str, Any]) -> PreToolUseHookInput:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": "tu-1",
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }


@pytest.mark.parametrize(
    "build",
    [
        {"policy": Policy.STRICT},
        {"policy": Policy.PERMISSIVE},
        {"policy": Policy.AUTONOMOUS, "containment": SANDBOX},
        {"interactive": False},
    ],
)
@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_the_driver_refuses_a_write_to_the_store_from_a_session_in_the_home(
    build: dict[str, Any], tool: str, _home: Path
) -> None:
    """
    Through the hook the CLI calls, so this fails if the gate stops asking
    ``classify`` and not only if ``classify`` changes.
    """
    session = AgentSession(Bridge(), "t", cwd=str(_home), **build)
    call = _gate_input(tool, _args(tool, trust.store_path()))
    out: Any = asyncio.run(session._pre_tool_use(call, None, HookContext(signal=None)))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_the_sandbox_denies_the_store_to_a_contained_commands_writes_and_not_its_reads() -> None:
    sandbox = json.loads(containment_settings())["sandbox"]
    assert denied_trust() in sandbox["filesystem"]["denyWrite"]
    assert denied_trust() in denied_record_writes()
    assert denied_trust() not in [entry["path"] for entry in sandbox["credentials"]["files"]]


@pytest.mark.real_config_dir
def test_the_sandbox_entry_is_where_the_store_is(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for xdg in (None, str(tmp_path / "xdg"), "relative/is/unset"):
        if xdg is None:
            monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        else:
            monkeypatch.setenv("XDG_CONFIG_HOME", xdg)
        assert posixpath.expanduser(denied_trust()) == str(trust.store_path()), xdg
