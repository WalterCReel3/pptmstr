"""
The shell of a link that names a local file, on a real temporary tree: what the reader
refuses on the descriptor, what a swap between two moments does, what is copied and
how, what a hover may touch, and what the opener is given.

Each test is named for the hazard it stands against. Where a check is the only thing
stopping a hazard, a second test removes the check and asserts the hazard goes through,
so the first is shown to depend on it.
"""

from __future__ import annotations

import os
import re
import socket
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import TypeVar, cast

import pytest

from pptmstr import localfiles
from pptmstr import localfiles_shell as shell_module
from pptmstr.localfiles import LinkContext, Mode, Refused, make_context
from pptmstr.localfiles_shell import (
    FACTS_MAX,
    NEGATIVE_TTL,
    SWEEP_LIMIT,
    Fact,
    FactState,
    LaunchDone,
    Launched,
    LocalFiles,
    Outcome,
    Ports,
    Prepared,
    PrepareDone,
    resolve,
)

T = TypeVar("T")

_MIMES = {
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".py": "text/x-python",
    ".html": "text/html",
    ".xhtml": "application/xhtml+xml",
    ".pdf": "application/pdf",
    ".png": "image/png",
}


def _mime_by_suffix(path: str) -> str:
    return _MIMES.get(Path(path).suffix.lower(), "text/plain")


def path_as_is(path: str, roots: tuple[str, ...] | None = None) -> str | None:
    """
    A resolver that follows nothing.
    """
    return path


@dataclass
class World:
    base: Path
    root: Path
    outside: Path
    copies: Path
    launched: list[list[str]] = field(default_factory=list)
    asked_default: list[str] = field(default_factory=list)

    def ports(self, **over: object) -> Ports:
        def default(mime: str) -> str:
            self.asked_default.append(mime)
            return "viewer.desktop"

        ports = Ports(
            launch=lambda argv: self.launched.append(list(argv)),
            xdg_mime=_mime_by_suffix,
            xdg_default=default,
            copy_dir=lambda: str(self.copies),
            platform="linux",
        )
        return replace(ports, **over)  # type: ignore[arg-type]

    def context(self, **over: object) -> LinkContext:
        args: dict[str, object] = {
            "base": str(self.root),
            "roots": [str(self.root)],
            "home": str(self.root),
        }
        args.update(over)
        return make_context(realpath=resolve, **args)  # type: ignore[arg-type]

    def write(self, where: str | Path, text: str | bytes = "# hello\n", mode: int = 0o644) -> Path:
        path = Path(where) if os.path.isabs(where) else self.root / where
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode() if isinstance(text, str) else text)
        path.chmod(mode)
        return path


@pytest.fixture
def world(tmp_path: Path) -> World:
    base = Path(os.path.realpath(tmp_path))
    root, outside = base / "root", base / "outside"
    root.mkdir()
    outside.mkdir()
    return World(base=base, root=root, outside=outside, copies=base / "copies")


@pytest.fixture
def narrower_treatment(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    What choice 4 provisionally set before the operator answered "Same as attended": a
    page refused for an unattended session, a copy of a page or of text from an unattended
    session, a copy of either in a region (``REGION_COPY``), and narrower roots. Each is a
    constant, and this puts each back.
    """
    monkeypatch.setattr(localfiles, "HTML_UNATTENDED", localfiles.HtmlRoute.REFUSED)
    monkeypatch.setattr(localfiles, "HTML_COPY_WHEN_UNATTENDED", True)
    monkeypatch.setattr(localfiles, "TEXT_COPY_WHEN_UNATTENDED", True)
    monkeypatch.setattr(localfiles, "REGION_COPY", True)
    monkeypatch.setattr(localfiles, "UNATTENDED_ROOTS_NARROWER", True)


@pytest.fixture
def html_as_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    An attended session's page as a copy with scripts blocked, the route that
    ``HTML_ATTENDED`` can be set back to. These tests are about what a copy is, and a page
    is the one kind a copy is made differently for.
    """
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.SCRIPTS_BLOCKED_COPY)


def prepare(
    world: World, destination: str, context: LinkContext | None = None, **over: object
) -> Prepared | Refused:
    ports = world.ports(**over)
    return shell_module._prepare(
        destination, context or world.context(), ports, shell_module._Copier(ports)
    )


def prepared(world: World, destination: str, context: LinkContext | None = None) -> Prepared:
    result = prepare(world, destination, context)
    assert isinstance(result, Prepared), result
    return result


def prepared_with(world: World, destination: str, **over: object) -> Prepared:
    result = prepare(world, destination, None, **over)
    assert isinstance(result, Prepared), result
    return result


def launch(world: World, ready: Prepared, **over: object) -> Launched | Refused:
    ports = world.ports(**over)
    return shell_module._launch(ready, ports, shell_module._Copier(ports))


def within(seconds: float, call: Callable[[], T]) -> T:
    """
    ``call()``, failing the test if it has not returned in ``seconds``.
    """
    box: list[T] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            box.append(call())
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), "the call hung"
    if errors:
        raise errors[0]
    return box[0]


def outcomes(files: LocalFiles, count: int = 1, timeout: float = 5.0) -> list[Outcome]:
    got: list[Outcome] = []
    deadline = time.monotonic() + timeout
    while len(got) < count and time.monotonic() < deadline:
        got.extend(files.drain())
        time.sleep(0.002)
    assert len(got) >= count, got
    return got


def refused_with(result: object, *words: str) -> None:
    assert isinstance(result, Refused), result
    for word in words:
        assert word in result.reason, result.reason


# ---------------------------------------------------------------------------
# Where a link may point, asked of a real tree
# ---------------------------------------------------------------------------


def test_a_dotdot_out_of_the_base_is_outside_the_roots(world: World) -> None:
    world.write(world.outside / "secret.md")
    refused_with(prepare(world, "../outside/secret.md"), "outside every root")


def test_a_dotdot_after_a_symlink_is_resolved_physically_not_folded_away(world: World) -> None:
    # `a` points two levels into the outside tree, so `a/../../secret.md` is
    # outside/secret.md. Folded lexically it would be root/secret.md, a decoy inside.
    (world.outside / "o1" / "o2").mkdir(parents=True)
    os.symlink(world.outside / "o1" / "o2", world.root / "a")
    world.write(world.outside / "secret.md", "the real one")
    world.write("secret.md", "the decoy")
    refused_with(prepare(world, "a/../../secret.md"), "outside every root")


def test_a_symlink_out_of_the_root_is_refused(world: World) -> None:
    world.write(world.outside / "secret.md")
    os.symlink(world.outside / "secret.md", world.root / "link.md")
    refused_with(prepare(world, "link.md"), "leaves every root through a symlink")


def test_a_symlink_loop_is_refused_and_not_placed(world: World) -> None:
    os.symlink(world.root / "b", world.root / "a")
    os.symlink(world.root / "a", world.root / "b")
    refused_with(prepare(world, "a"), "loop")


class Looks:
    """
    Every path ``os.lstat`` and ``os.readlink`` are asked about, while it is installed.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.lstat: list[str] = []
        self.readlink: list[str] = []
        real_lstat, real_readlink = os.lstat, os.readlink

        def lstat(path: str | os.PathLike[str], *args: object, **kwargs: object) -> os.stat_result:
            self.lstat.append(os.fspath(path))
            return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

        def readlink(path: str | os.PathLike[str], *args: object, **kwargs: object) -> str:
            self.readlink.append(os.fspath(path))
            return real_readlink(path, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(os, "lstat", lstat)
        monkeypatch.setattr(os, "readlink", readlink)


def under(path: str, directory: Path) -> bool:
    return Path(path).is_relative_to(directory)


def test_a_symlink_inside_a_root_that_leaves_every_root_costs_one_readlink_and_no_lstat_beyond(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    (world.outside / "deep").mkdir()
    world.write(world.outside / "deep" / "x.md")
    os.symlink(world.outside, world.root / "out")
    looks = Looks(monkeypatch)
    found = resolve(str(world.root / "out" / "deep" / "x.md"), (str(world.root),))
    assert found is None
    assert looks.readlink == [str(world.root / "out")]
    assert not [each for each in looks.lstat if under(each, world.outside)], looks.lstat


def test_a_symlink_to_a_network_automount_is_not_looked_into(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.symlink("/net/attacker.example/share", world.root / "mount")
    looks = Looks(monkeypatch)
    assert resolve(str(world.root / "mount" / "notes.md"), (str(world.root),)) is None
    assert not [each for each in looks.lstat if each.startswith("/net")], looks.lstat
    assert looks.readlink == [str(world.root / "mount")]


def test_a_path_that_is_neither_inside_a_root_nor_above_one_is_not_looked_at(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = Looks(monkeypatch)
    assert resolve("/net/attacker.example/x.md", (str(world.root),)) is None
    assert looks.lstat == [], looks.lstat


def test_the_ancestors_of_a_root_are_walked_and_a_path_inside_it_is_resolved(
    world: World,
) -> None:
    real = world.write("a/real.md")
    os.symlink(real, world.root / "a" / "alias.md")
    found = resolve(str(world.root / "a" / "alias.md"), (str(world.root),))
    assert found == str(real)


def test_a_symlink_that_stays_inside_the_roots_is_followed_through_a_second_root(
    world: World,
) -> None:
    second = world.base / "second"
    second.mkdir()
    real = world.write(second / "x.md")
    os.symlink(second, world.root / "to-second")
    roots = (str(world.root), str(second))
    assert resolve(str(world.root / "to-second" / "x.md"), roots) == str(real)
    assert resolve(str(world.root / "to-second" / "x.md"), (str(world.root),)) is None


@pytest.mark.parametrize("roots", [None, "inside"])
def test_a_symlink_loop_is_none_with_or_without_a_bound(world: World, roots: str | None) -> None:
    os.symlink(world.root / "b", world.root / "a")
    os.symlink(world.root / "a", world.root / "b")
    bound = None if roots is None else (str(world.root),)
    assert resolve(str(world.root / "a"), bound) is None
    assert resolve(str(world.root / "a" / "x.md"), bound) is None


def test_resolve_without_a_bound_agrees_with_the_tree_for_every_shape_of_path(
    world: World,
) -> None:
    from pptmstr import tree

    real = world.root / "real"
    real.mkdir()
    world.write(real / "f.md")
    os.symlink(real, world.root / "dir")
    os.symlink("real/f.md", world.root / "rel")
    os.symlink(world.root / "dir" / "f.md", world.root / "chain")
    os.symlink("../outside", world.root / "up")
    paths = [
        world.root / "dir" / "f.md",
        world.root / "rel",
        world.root / "chain",
        world.root / "up" / "x",
        world.root / "dir" / ".." / "rel",
        world.root / "missing" / "x.md",
        world.root / "missing" / ".." / "real" / "f.md",
        world.root / "real" / "f.md" / "below",
        world.root / "." / "real" / "." / "f.md",
        world.root,
    ]
    for path in paths:
        expected = tree.placed(Path(path))
        assert resolve(str(path)) == (None if expected is None else str(expected)), path


def test_a_symlink_to_a_file_inside_the_root_is_followed_and_shown_resolved(world: World) -> None:
    real = world.write("real.md")
    os.symlink(real, world.root / "alias.md")
    ready = prepared(world, "alias.md")
    assert ready.resolved == str(real)
    assert ready.launch_path == str(real)


def test_a_root_that_is_a_symlink_is_resolved_before_it_is_compared(world: World) -> None:
    os.symlink(world.root, world.base / "rootlink")
    world.write("x.md")
    link = str(world.base / "rootlink")
    ready = prepared(world, "x.md", world.context(base=link, roots=[link]))
    assert ready.resolved == str(world.root / "x.md")


def test_a_credential_path_under_a_home_that_is_a_root_is_refused(world: World) -> None:
    world.write(".ssh/id_ed25519", "key")
    context = world.context(denied=[str(world.root / ".ssh")])
    refused_with(prepare(world, ".ssh/id_ed25519", context), "credentials")


@pytest.mark.parametrize("path", ["/proc/self/environ", "/dev/zero"])
def test_the_kernels_files_are_never_opened_even_under_a_root_of_slash(
    world: World, path: str
) -> None:
    context = world.context(base="/", roots=["/"])
    refused_with(prepare(world, path, context), "is not opened")


def test_a_fifo_is_refused_without_waiting_for_a_writer(world: World) -> None:
    os.mkfifo(world.root / "pipe.md")
    result = within(5, lambda: prepare(world, "pipe.md"))
    refused_with(result, "FIFO")


def test_a_directory_is_refused_on_what_was_opened(world: World) -> None:
    (world.root / "sub").mkdir()
    refused_with(prepare(world, "sub"), "directory")


def test_a_socket_is_refused(world: World) -> None:
    try:
        sock = socket.socket(socket.AF_UNIX)
    except OSError:
        pytest.skip("this environment does not allow a socket")
    try:
        try:
            sock.bind(str(world.root / "s"))
        except OSError:
            pytest.skip("the socket could not be bound here")
        refused_with(prepare(world, "s"), "socket")
    finally:
        sock.close()


def test_a_relative_path_with_no_base_is_refused(world: World) -> None:
    world.write("x.md")
    refused_with(prepare(world, "x.md", world.context(base=None)), "folder to start from")


def test_a_missing_file_is_refused_with_a_reason(world: World) -> None:
    refused_with(prepare(world, "nope.md"), "does not exist")


def test_a_deleted_file_held_open_is_refused() -> None:
    @dataclass
    class Gone:
        st_mode: int = stat.S_IFREG | 0o644
        st_nlink: int = 0

    context = make_context("/r", ["/r"], realpath=path_as_is)
    ports = replace(
        Ports(), fstat=lambda fd: cast(os.stat_result, Gone()), fd_path=lambda fd: "/r/x"
    )
    result = shell_module._inspect(0, context, ports, None)
    refused_with(result, "deleted")


# ---------------------------------------------------------------------------
# The swap between place and open
# ---------------------------------------------------------------------------


def _swapping_a_parent(world: World) -> Callable[[str], int]:
    parent = world.root / "d"
    parent.mkdir()
    world.write(parent / "x.md", "harmless")
    world.write(world.outside / "x.md", "outside the roots")

    def swapping_open(path: str) -> int:
        # `place` has answered root/d/x.md; now `d` becomes a link out.
        for child in parent.iterdir():
            child.unlink()
        parent.rmdir()
        os.symlink(world.outside, parent)
        return os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)

    return swapping_open


def test_a_parent_swapped_for_a_symlink_after_place_is_refused_by_the_descriptors_own_path(
    world: World,
) -> None:
    result = prepare(world, "d/x.md", open_fd=_swapping_a_parent(world))
    refused_with(result, "outside the folders")


def test_without_the_descriptor_path_check_the_swapped_parent_opens_a_file_outside_the_roots(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shell_module, "_fd_path_refusal", lambda *args: None)
    result = prepare(world, "d/x.md", open_fd=_swapping_a_parent(world))
    assert isinstance(result, Prepared)
    assert result.resolved == str(world.outside / "x.md")


# ---------------------------------------------------------------------------
# The swap between PREPARE and LAUNCH
# ---------------------------------------------------------------------------


def _attended_original(world: World) -> tuple[Prepared, Path]:
    path = world.write("doc.md", "# the file the operator was shown\n")
    ready = prepared(world, "doc.md")
    assert ready.mode is Mode.ORIGINAL
    assert ready.launch_path == str(path)
    return ready, path


def _replaced_by_another_file(world: World, path: Path) -> None:
    other = world.write("other.md", "# another file of the same name\n")
    os.replace(other, path)


def _replaced_by_a_symlink_to_a_program(world: World, path: Path) -> None:
    program = world.write(world.outside / "prog", "#!/bin/sh\necho hi\n", 0o755)
    path.unlink()
    os.symlink(program, path)


def _replaced_by_a_symlink_to_the_outside_page(world: World, path: Path) -> None:
    path.unlink()
    os.symlink(world.outside / "x.html", path)


def _given_an_execute_bit(world: World, path: Path) -> None:
    path.chmod(0o755)


def _rewritten_to_begin_with_a_shebang(world: World, path: Path) -> None:
    path.write_text("#!/bin/sh\necho hi\n")


SWAPS: list[tuple[str, Callable[[World, Path], None], str]] = [
    ("another file of the same name", _replaced_by_another_file, "inode"),
    ("a symlink to an executable", _replaced_by_a_symlink_to_a_program, "symbolic link"),
    ("an execute bit added", _given_an_execute_bit, "mode"),
    ("content that begins #!", _rewritten_to_begin_with_a_shebang, "size"),
]


@pytest.mark.parametrize(("name", "swap", "word"), SWAPS, ids=[s[0] for s in SWAPS])
def test_a_file_swapped_between_prepare_and_launch_is_not_opened(
    world: World, name: str, swap: Callable[[World, Path], None], word: str
) -> None:
    ready, path = _attended_original(world)
    swap(world, path)
    refused_with(launch(world, ready), word)
    assert world.launched == []


def test_an_in_place_rewrite_of_the_same_size_with_the_time_put_back_is_still_a_change(
    world: World,
) -> None:
    ready, path = _attended_original(world)
    before = path.stat()
    time.sleep(0.05)  # the kernel stamps times on a coarse tick
    path.write_text("# the file the operator was shoWn\n")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (
        before.st_size,
        before.st_mtime_ns,
        before.st_ino,
    )
    refused_with(launch(world, ready), "change time")
    assert world.launched == []


def test_a_file_swapped_while_the_system_is_asked_what_it_is_is_not_opened(
    world: World,
) -> None:
    ready, path = _attended_original(world)

    def swapping_query(launched: str) -> str:
        _replaced_by_another_file(world, path)
        return "text/markdown"

    refused_with(launch(world, ready, xdg_mime=swapping_query), "while the system was asked")
    assert world.launched == []


def test_a_file_written_in_place_while_the_system_is_asked_is_not_opened(
    world: World,
) -> None:
    ready, path = _attended_original(world)
    asked = []

    def rewriting_query(launched: str) -> str:
        asked.append(launched)
        with path.open("a") as out:
            out.write("more\n")
        return "text/markdown"

    refused_with(launch(world, ready, xdg_mime=rewriting_query), "changed")
    assert asked and world.launched == []


def test_without_the_look_after_the_query_a_file_swapped_during_it_is_opened(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready, path = _attended_original(world)
    monkeypatch.setattr(shell_module, "_unchanged_since_asked", lambda prepared, ports: None)

    def swapping_query(launched: str) -> str:
        _replaced_by_another_file(world, path)
        return "text/markdown"

    assert isinstance(launch(world, ready, xdg_mime=swapping_query), Launched)


def test_without_the_identity_check_another_file_of_the_same_name_is_opened(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready, path = _attended_original(world)
    _replaced_by_another_file(world, path)
    monkeypatch.setattr(shell_module, "_changed", lambda before, after: ())
    assert isinstance(launch(world, ready), Launched)
    assert world.launched == [["xdg-open", str(path)]]


@pytest.mark.parametrize(
    ("swap", "word"),
    [
        (_replaced_by_a_symlink_to_a_program, "symbolic link"),
        (_given_an_execute_bit, "executable"),
        (_rewritten_to_begin_with_a_shebang, "#!"),
    ],
)
def test_the_other_refusals_hold_a_swap_even_without_the_identity_check(
    world: World, monkeypatch: pytest.MonkeyPatch, swap: Callable[[World, Path], None], word: str
) -> None:
    ready, path = _attended_original(world)
    swap(world, path)
    monkeypatch.setattr(shell_module, "_changed", lambda before, after: ())
    refused_with(launch(world, ready), word)
    assert world.launched == []


def test_a_parent_renamed_and_replaced_by_a_link_to_it_is_a_different_path_at_launch(
    world: World,
) -> None:
    # The same inode, so the identity is unchanged; only the descriptor's path differs.
    world.write("d/x.md", "# same file\n")
    ready = prepared(world, "d/x.md")
    os.rename(world.root / "d", world.root / "d_old")
    os.symlink(world.root / "d_old", world.root / "d")
    refused_with(launch(world, ready), "no longer at the path")
    assert world.launched == []


def test_a_file_that_is_xdg_typed_as_a_program_at_launch_is_not_opened(world: World) -> None:
    ready, path = _attended_original(world)
    ports = world.ports(xdg_mime=lambda p: "application/x-executable")
    result = shell_module._launch(ready, ports, shell_module._Copier(ports))
    refused_with(result, "application/x-executable")
    assert world.launched == []


def test_an_unchanged_original_is_launched_with_exactly_the_opener_and_the_resolved_path(
    world: World,
) -> None:
    ready, path = _attended_original(world)
    assert launch(world, ready) == Launched(str(path))
    assert world.launched == [["xdg-open", str(path)]]
    assert os.path.isabs(world.launched[0][1])


def test_an_original_whose_resolved_path_holds_a_newline_is_not_handed_over(
    world: World,
) -> None:
    target = world.write("a\nb.md", "# fine\n")
    os.symlink(target, world.root / "ok.md")
    refused_with(prepare(world, "ok.md"), "resolved path")


def test_an_original_with_a_space_in_its_path_is_one_argument(world: World) -> None:
    path = world.write("my notes.md", "# fine\n")
    ready = prepared(world, "my%20notes.md")
    assert launch(world, ready) == Launched(str(path))
    assert world.launched == [["xdg-open", str(path)]]


def test_the_opener_on_macos_is_open(world: World) -> None:
    ready, path = _attended_original(world)
    ports = world.ports(platform="darwin")
    shell_module._launch(ready, ports, shell_module._Copier(ports))
    assert world.launched == [["open", str(path)]]


def test_a_platform_with_no_opener_is_a_refusal_and_starts_nothing(world: World) -> None:
    ready, _ = _attended_original(world)
    ports = world.ports(platform="plan9")
    refused_with(shell_module._launch(ready, ports, shell_module._Copier(ports)), "plan9")
    assert world.launched == []


def test_a_launcher_that_raises_is_a_one_line_refusal(world: World) -> None:
    ready, _ = _attended_original(world)

    def explode(argv: object) -> None:
        raise RuntimeError("line one\nline two")

    ports = world.ports(launch=explode)
    result = shell_module._launch(ready, ports, shell_module._Copier(ports))
    refused_with(result, "RuntimeError")
    assert isinstance(result, Refused) and "\n" not in result.reason


# ---------------------------------------------------------------------------
# What is read, and how much
# ---------------------------------------------------------------------------


def test_a_large_text_file_is_read_only_to_the_head_for_an_original(world: World) -> None:
    world.write("big.md", "x" * 200_000)
    seen: list[int] = []

    def counting_read(fd: int, count: int) -> bytes:
        data = os.read(fd, count)
        seen.append(len(data))
        return data

    ready = prepare(world, "big.md", read=counting_read, head_size=4096)
    assert isinstance(ready, Prepared)
    assert sum(seen) == 4096


@pytest.mark.usefixtures("html_as_copy")
def test_a_file_larger_than_the_copy_cap_is_refused_having_read_one_byte_past_it(
    world: World,
) -> None:
    world.write("big.html", "<p>" + "x" * 10_000)
    seen: list[int] = []

    def counting_read(fd: int, count: int) -> bytes:
        data = os.read(fd, count)
        seen.append(len(data))
        return data

    result = prepare(world, "big.html", read=counting_read, head_size=512, copy_cap=2048)
    refused_with(result, "larger than 2048 bytes")
    assert sum(seen) == 2049
    assert not world.copies.exists() or list(world.copies.iterdir()) == []


@pytest.mark.usefixtures("html_as_copy")
def test_a_file_that_says_it_is_empty_and_never_ends_is_read_only_to_the_cap(
    world: World,
) -> None:
    world.write("liar.html", "<p>")
    asked: list[int] = []

    def endless(fd: int, count: int) -> bytes:
        asked.append(count)
        return b"<" * count

    def says_zero(fd: int) -> os.stat_result:
        real = os.fstat(fd)
        fields = {n: getattr(real, n) for n in dir(real) if n.startswith("st_")}
        fields["st_size"] = 0
        return cast(os.stat_result, SimpleNamespace(**fields))

    result = prepare(
        world, "liar.html", read=endless, fstat=says_zero, head_size=256, copy_cap=1024
    )
    refused_with(result, "larger than 1024 bytes")
    assert sum(asked) == 1025


def test_a_read_that_fails_is_a_refusal_not_an_exception(world: World) -> None:
    world.write("x.md")

    def failing(fd: int, count: int) -> bytes:
        raise OSError(5, "Input/output error")

    refused_with(prepare(world, "x.md", read=failing), "could not be read")


# ---------------------------------------------------------------------------
# The copy
# ---------------------------------------------------------------------------

_COPY_NAME = re.compile(r"[0-9a-f]{16}\.(html|pdf|png|jpg|gif|webp|md|txt)")


def _html_copy(world: World, name: str = "page.html") -> Prepared:
    world.write(name, "<!doctype html><title>t</title><p>hello")
    ready = prepared(world, name)
    assert ready.mode is Mode.COPY
    return ready


@pytest.mark.usefixtures("html_as_copy")
def test_an_html_page_is_handed_over_as_a_private_0600_copy_in_a_0700_folder(
    world: World,
) -> None:
    ready = _html_copy(world)
    copy = Path(ready.launch_path)
    assert copy.parent == world.copies
    assert _COPY_NAME.fullmatch(copy.name)
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert copy.stat().st_mode & 0o111 == 0
    assert stat.S_IMODE(world.copies.stat().st_mode) == 0o700
    assert b"Content-Security-Policy" in copy.read_bytes()
    assert ready.scripts_blocked is True


_PAST_THE_HEAD = "<p>" + "x" * (70 * 1024)


@pytest.mark.parametrize(
    ("tail", "word"),
    [
        ('<meta http-equiv="refresh" content="0;url=file:///etc/hostname">', "redirects itself"),
        ("<p>\x1b$B</p>", "escape byte"),
    ],
    ids=["a meta refresh", "an escape byte"],
)
@pytest.mark.usefixtures("html_as_copy")
def test_a_page_whose_redirect_or_escape_lies_past_the_head_is_not_copied(
    world: World, tail: str, word: str
) -> None:
    world.write("late.html", _PAST_THE_HEAD + tail)
    refused_with(prepare(world, "late.html"), word)
    assert not world.copies.exists() or list(world.copies.iterdir()) == []


@pytest.mark.usefixtures("html_as_copy")
def test_a_large_page_with_neither_is_copied_whole(world: World) -> None:
    world.write("big.html", _PAST_THE_HEAD)
    ready = prepared(world, "big.html")
    assert Path(ready.launch_path).read_bytes().endswith(_PAST_THE_HEAD.encode())


@pytest.mark.usefixtures("html_as_copy")
def test_without_the_check_on_every_byte_a_redirect_past_the_head_is_copied(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shell_module, "page_refusal", lambda data: None)
    world.write("late.html", _PAST_THE_HEAD + '<meta http-equiv="refresh" content="0;url=x">')
    assert isinstance(prepare(world, "late.html"), Prepared)


# ---------------------------------------------------------------------------
# An attended session's page: the original, its scripts running
# ---------------------------------------------------------------------------

_SCRIPTED = '<!doctype html><title>t</title><script>document.title = "x"</script><p>hi'


def _attended_page(world: World, name: str = "page.html", text: str = _SCRIPTED) -> Prepared:
    world.write(name, text)
    ready = prepared(world, name)
    assert ready.mode is Mode.ORIGINAL and ready.kind.name == "HTML"
    return ready


def test_an_attended_page_is_prepared_as_the_original_and_nothing_is_launched_by_it(
    world: World,
) -> None:
    ready = _attended_page(world)
    path = str(world.root / "page.html")
    assert (ready.resolved, ready.launch_path, ready.scripts_blocked) == (path, path, False)
    assert ready.mime == "text/html" and ready.handler == "viewer.desktop"
    assert world.launched == [], "a click prepares; only a confirm launches"
    assert not world.copies.exists(), "no copy is made of an original"


def test_an_attended_page_is_launched_with_exactly_the_opener_and_the_original(
    world: World,
) -> None:
    ready = _attended_page(world)
    assert launch(world, ready) == Launched(str(world.root / "page.html"))
    assert world.launched == [["xdg-open", str(world.root / "page.html")]]


@pytest.mark.parametrize(
    "page",
    [
        '<meta http-equiv="refresh" content="0;url=file:///etc/hostname"><p>x',
        "<p>\x1b$B</p>",
        "<p>x</p>" + "y" * (70 * 1024) + '<meta http-equiv="refresh" content="0">',
    ],
    ids=["a meta refresh", "an escape byte", "a refresh past the head"],
)
def test_the_page_policy_refusals_do_not_apply_to_an_original(world: World, page: str) -> None:
    ready = _attended_page(world, text=page)
    assert isinstance(launch(world, ready), Launched)


@pytest.mark.parametrize(
    "page",
    ['<meta http-equiv="refresh" content="0">', "<p>\x1b$B</p>"],
    ids=["a meta refresh", "an escape byte"],
)
@pytest.mark.usefixtures("html_as_copy")
def test_the_page_policy_refusals_still_apply_to_a_copy_found_in_the_head(
    world: World, page: str
) -> None:
    world.write("p.html", "<!doctype html>" + page)
    refused_with(prepare(world, "p.html"), "redirects itself" if "refresh" in page else "escape")
    assert not world.copies.exists() or list(world.copies.iterdir()) == []


@pytest.mark.parametrize("mime", ["text/plain", "text/markdown", "application/xml", ""])
def test_an_original_page_must_be_typed_text_html_by_the_system(world: World, mime: str) -> None:
    world.write("p.html", _SCRIPTED)
    refused_with(prepare(world, "p.html", xdg_mime=lambda p: mime))
    ready = _attended_page(world, "q.html")
    refused_with(launch(world, ready, xdg_mime=lambda p: mime))
    assert world.launched == []


def test_an_original_page_with_no_registered_handler_is_refused(world: World) -> None:
    world.write("p.html", _SCRIPTED)
    refused_with(prepare(world, "p.html", xdg_default=lambda mime: ""), "no handler")


@pytest.mark.parametrize(
    ("swap", "word"),
    [
        (lambda w, p: p.write_text("<p>rewritten and longer than before\n"), "size"),
        (lambda w, p: os.chmod(p, 0o755), "mode"),
        (lambda w, p: p.write_text("#!/bin/sh\n" + _SCRIPTED), "size"),
        (lambda w, p: _replaced_by_another_file(w, p), "inode"),
        (_replaced_by_a_symlink_to_the_outside_page, "symbolic link"),
    ],
    ids=["rewritten", "chmod", "shebang", "replaced", "symlink"],
)
def test_a_page_swapped_between_prepare_and_launch_is_not_opened(
    world: World, swap: Callable[[World, Path], None], word: str
) -> None:
    world.write(world.outside / "x.html", "<p>")
    ready = _attended_page(world)
    swap(world, world.root / "page.html")
    refused_with(launch(world, ready), word)
    assert world.launched == []


@pytest.mark.parametrize(
    ("swap", "word"),
    [
        (lambda w, p: os.chmod(p, 0o755), "executable"),
        (lambda w, p: p.write_text("#!/bin/sh\n" + _SCRIPTED), "now looks like text"),
        (_replaced_by_a_symlink_to_the_outside_page, "symbolic link"),
    ],
    ids=["chmod", "shebang", "symlink"],
)
def test_the_other_refusals_hold_a_swapped_page_even_without_the_identity_check(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    swap: Callable[[World, Path], None],
    word: str,
) -> None:
    world.write(world.outside / "x.html", "<p>")
    ready = _attended_page(world)
    swap(world, world.root / "page.html")
    monkeypatch.setattr(shell_module, "_changed", lambda before, after: ())
    refused_with(launch(world, ready), word)
    assert world.launched == []


def test_a_page_in_a_directory_an_autonomous_session_writes_is_the_original(
    world: World,
) -> None:
    path = world.write("auto/p.html", _SCRIPTED)
    context = world.context(unattended_regions=[str(world.root / "auto")])
    ready = prepared(world, "auto/p.html", context)
    assert ready.mode is Mode.ORIGINAL and ready.scripts_blocked is False
    assert ready.in_region is True
    assert launch(world, ready) == Launched(str(path))
    assert world.launched == [["xdg-open", str(path)]]


def test_the_modal_says_a_file_lies_where_an_autonomous_session_can_write_whatever_the_route(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.write("auto/p.html", _SCRIPTED)
    world.write("auto/n.md")
    world.write("n.md")
    context = world.context(unattended_regions=[str(world.root / "auto")])
    said = "in a folder an autonomous session can write"
    for destination in ("auto/p.html", "auto/n.md"):
        lines = dict(shell_module.confirm_lines(prepared(world, destination, context)))
        assert lines["where"].startswith(said), destination
    assert "where" not in dict(shell_module.confirm_lines(prepared(world, "n.md", context)))
    monkeypatch.setattr(localfiles, "REGION_COPY", True)
    for destination in ("auto/p.html", "auto/n.md"):
        ready = prepared(world, destination, context)
        assert ready.mode is Mode.COPY, "an attended writer's link gets the copy"
        assert dict(shell_module.confirm_lines(ready))["where"].startswith(said)
    assert "where" not in dict(shell_module.confirm_lines(prepared(world, "n.md", context)))


def test_an_xhtml_page_is_the_original_when_the_system_types_it_so(world: World) -> None:
    path = world.write("p.xhtml", _SCRIPTED)
    ready = prepared(world, "p.xhtml")
    assert ready.mode is Mode.ORIGINAL and ready.mime == "application/xhtml+xml"
    assert launch(world, ready) == Launched(str(path))
    assert world.launched == [["xdg-open", str(path)]]


@pytest.mark.usefixtures("html_as_copy")
def test_an_xhtml_page_is_a_copy_named_html_that_the_system_types_text_html(world: World) -> None:
    world.write("p.xhtml", _SCRIPTED)
    ready = prepared(world, "p.xhtml")
    assert ready.mode is Mode.COPY and ready.scripts_blocked is True
    assert Path(ready.launch_path).suffix == ".html" and ready.mime == "text/html"
    assert b"Content-Security-Policy" in Path(ready.launch_path).read_bytes()
    assert launch(world, ready) == Launched(ready.launch_path)
    assert world.launched == [["xdg-open", ready.launch_path]]


def test_a_page_from_an_unattended_session_is_the_original_and_the_modal_says_so(
    world: World,
) -> None:
    path = world.write("p.html", _SCRIPTED)
    context = world.context(unattended=True, unattended_roots=[str(world.root)])
    ready = prepared(world, "p.html", context)
    assert ready.mode is Mode.ORIGINAL and ready.scripts_blocked is False
    assert ready.unattended is True
    lines = dict(shell_module.confirm_lines(ready))
    assert lines["page"].startswith("opens the original; its scripts will run")
    assert lines["from"] == "a session nobody was watching"
    assert world.launched == []
    assert launch(world, ready) == Launched(str(path))
    assert world.launched == [["xdg-open", str(path)]]


@pytest.mark.usefixtures("narrower_treatment")
def test_a_page_in_an_autonomous_sessions_directory_is_the_blocked_copy_when_narrower(
    world: World,
) -> None:
    world.write("auto/p.html", _SCRIPTED)
    context = world.context(unattended_regions=[str(world.root / "auto")])
    ready = prepared(world, "auto/p.html", context)
    assert ready.mode is Mode.COPY and ready.scripts_blocked is True
    assert b"Content-Security-Policy" in Path(ready.launch_path).read_bytes()
    assert ready.launch_path != str(world.root / "auto" / "p.html")
    assert launch(world, ready) == Launched(ready.launch_path)
    assert world.launched == [["xdg-open", ready.launch_path]]


@pytest.mark.usefixtures("narrower_treatment")
def test_a_page_from_an_unattended_session_is_refused_when_narrower(world: World) -> None:
    world.write("p.html", _SCRIPTED)
    context = world.context(
        unattended=True, unattended_roots=[str(world.root)], base=str(world.root)
    )
    refused_with(prepare(world, "p.html", context), "not opened in a browser")
    assert world.launched == []


def test_a_page_that_is_an_original_at_prepare_and_a_copy_by_launch_is_not_opened(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = _attended_page(world)
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.SCRIPTS_BLOCKED_COPY)
    refused_with(launch(world, ready), "now handed over as a copy")
    assert world.launched == []


def test_the_modal_for_an_original_page_says_its_scripts_will_run(world: World) -> None:
    lines = dict(shell_module.confirm_lines(_attended_page(world)))
    assert lines["page"] == (
        "opens the original; its scripts will run in your browser, with your network"
    )
    assert lines["opens"] == str(world.root / "page.html")
    assert (lines["type"], lines["opened by"]) == ("text/html", "viewer.desktop")
    assert lines["given"].startswith(Mode.ORIGINAL.value) and "copy" not in lines


@pytest.mark.usefixtures("html_as_copy")
def test_the_modal_for_a_copy_keeps_its_wording(world: World) -> None:
    lines = dict(shell_module.confirm_lines(_html_copy(world)))
    assert lines["page"] == (
        "scripts blocked in this copy; links in the page can still open other pages"
    )
    assert lines["given"].startswith(Mode.COPY.value) and "copy" in lines


@pytest.mark.parametrize("hostile", ["-rf.html", "a\nb.html", "x‮y.html", "--help.html"])
@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_is_named_by_us_whatever_the_original_is_called(world: World, hostile: str) -> None:
    target = world.write(hostile, "<p>hello")
    os.symlink(target, world.root / "ok.html")
    ready = prepared(world, "ok.html")
    assert ready.mode is Mode.COPY
    name = os.path.basename(ready.launch_path)
    assert _COPY_NAME.fullmatch(name), name
    assert hostile not in ready.launch_path
    assert launch(world, ready) == Launched(ready.launch_path)
    assert world.launched == [["xdg-open", ready.launch_path]]


def test_a_pdf_is_handed_over_as_a_copy_of_the_bytes_read_from_the_descriptor(
    world: World,
) -> None:
    world.write("d.pdf", b"%PDF-1.4\nbody")
    ready = prepared(world, "d.pdf")
    assert ready.mode is Mode.COPY
    assert Path(ready.launch_path).read_bytes() == b"%PDF-1.4\nbody"


def test_text_from_an_unattended_session_is_the_original(world: World) -> None:
    path = world.write("n.md", "# notes\n")
    context = world.context(unattended=True, unattended_roots=[str(world.root)])
    ready = prepared(world, "n.md", context)
    assert ready.mode is Mode.ORIGINAL and ready.launch_path == str(path)
    assert ready.unattended is True
    assert launch(world, ready) == Launched(str(path))


@pytest.mark.usefixtures("narrower_treatment")
def test_text_from_an_unattended_session_is_a_copy_and_the_original_is_never_given_when_narrower(
    world: World,
) -> None:
    world.write("n.md", "# notes\n")
    context = world.context(unattended=True, unattended_roots=[str(world.root)])
    ready = prepared(world, "n.md", context)
    assert ready.mode is Mode.COPY
    assert ready.launch_path != str(world.root / "n.md")
    assert ready.unattended is True


@pytest.mark.usefixtures("html_as_copy")
def test_a_symlinked_copy_folder_is_refused(world: World) -> None:
    os.symlink(world.outside, world.copies)
    world.write("p.html", "<p>")
    refused_with(prepare(world, "p.html"), "symbolic link")
    assert list(world.outside.iterdir()) == []


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_folder_under_a_symlinked_parent_is_refused_and_nothing_is_written(
    world: World,
) -> None:
    os.symlink(world.outside, world.base / "parent")
    world.write("p.html", "<p>")
    where = world.base / "parent" / "copies"
    result = prepare(world, "p.html", copy_dir=lambda: str(where))
    refused_with(result, "symbolic link")
    assert list(world.outside.rglob("*.html")) == []
    assert list(world.outside.rglob("*.tmp")) == []


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_folder_named_with_dots_is_used_at_its_normal_path(world: World) -> None:
    world.write("p.html", "<p>")
    (world.base / "x").mkdir()
    where = world.base / "x" / ".." / "copies"
    ready = prepared_with(world, "p.html", copy_dir=lambda: str(where))
    assert Path(ready.launch_path).parent == world.copies


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_folder_that_another_user_owns_is_refused(world: World) -> None:
    world.copies.mkdir(mode=0o700)
    world.write("p.html", "<p>")
    refused_with(prepare(world, "p.html", euid=lambda: os.geteuid() + 1), "not owned")


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_folder_that_is_not_private_is_refused(world: World) -> None:
    world.copies.mkdir()
    world.copies.chmod(0o755)
    world.write("p.html", "<p>")
    refused_with(prepare(world, "p.html"), "not private")


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_folder_whose_name_cannot_be_one_argument_is_refused_and_leaves_nothing(
    world: World,
) -> None:
    odd = world.base / "co\npies"
    world.write("p.html", "<p>")
    result = prepare(world, "p.html", copy_dir=lambda: str(odd))
    refused_with(result, "resolved path")
    assert list(odd.iterdir()) == []


@pytest.mark.usefixtures("html_as_copy")
def test_the_identity_of_a_copy_is_the_one_its_own_descriptor_has_not_the_names(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A writer that replaces the name between the rename and the first look must not have
    its file's identity recorded as ours: LAUNCH compares the name with what we wrote.
    """
    world.write("p.html", "<p>")
    real_replace = os.replace

    def replace_then_swap(src: str, dst: str, **kwargs: int) -> None:
        real_replace(src, dst, **kwargs)  # type: ignore[arg-type]
        dfd = kwargs["dst_dir_fd"]
        os.unlink(dst, dir_fd=dfd)
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=dfd)
        os.write(fd, b"<script>alert(1)</script>")
        os.close(fd)

    monkeypatch.setattr(os, "replace", replace_then_swap)
    ready = prepared_with(world, "p.html")
    monkeypatch.undo()
    assert b"alert(1)" in Path(ready.launch_path).read_bytes()
    refused_with(launch(world, ready), "inode")
    assert world.launched == []


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_that_was_changed_after_prepare_is_not_opened(world: World) -> None:
    ready = _html_copy(world)
    Path(ready.launch_path).write_text("<script>alert(1)</script>")
    refused_with(launch(world, ready), "copy changed")
    assert world.launched == []


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_replaced_by_a_symlink_is_not_opened(world: World) -> None:
    ready = _html_copy(world)
    copy = Path(ready.launch_path)
    copy.unlink()
    os.symlink(world.write(world.outside / "x.html", "<p>"), copy)
    refused_with(launch(world, ready), "not a regular file")
    assert world.launched == []


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_that_is_gone_is_not_opened(world: World) -> None:
    ready = _html_copy(world)
    Path(ready.launch_path).unlink()
    refused_with(launch(world, ready), "gone")


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_whose_type_xdg_disagrees_about_is_removed_and_refused(world: World) -> None:
    world.write("p.html", "<p>")
    result = prepare(world, "p.html", xdg_mime=lambda p: "application/x-executable")
    refused_with(result, "application/x-executable")
    assert list(world.copies.iterdir()) == []


@pytest.mark.usefixtures("html_as_copy")
def test_an_unchanged_copy_is_launched_with_exactly_the_opener_and_the_copy(
    world: World,
) -> None:
    ready = _html_copy(world)
    assert launch(world, ready) == Launched(ready.launch_path)
    assert world.launched == [["xdg-open", ready.launch_path]]


@pytest.mark.usefixtures("html_as_copy")
def test_a_copy_a_day_old_is_removed_when_the_next_is_made_and_nothing_else_is(
    world: World,
) -> None:
    world.copies.mkdir(mode=0o700)
    stale = world.write(world.copies / "0123456789abcdef.html", "<p>old")
    stranger = world.write(world.copies / "notes.txt", "not ours")
    two_days = time.time() - 2 * 24 * 60 * 60
    for path in (stale, stranger):
        os.utime(path, (two_days, two_days))
    _html_copy(world)
    assert not stale.exists()
    assert stranger.exists()


@pytest.mark.usefixtures("html_as_copy")
def test_the_copies_a_run_made_are_removed_when_it_closes(world: World) -> None:
    world.write("p.html", "<p>")
    world.copies.mkdir(mode=0o700)
    other = world.write(world.copies / "fedcba9876543210.html", "<p>another run")
    files = LocalFiles(world.ports())
    files.click("p.html", world.context())
    done = outcomes(files)[0]
    assert isinstance(done, PrepareDone) and isinstance(done.result, Prepared)
    copy = Path(done.result.launch_path)
    assert copy.exists()
    files.close()
    assert not copy.exists()
    assert other.exists()


# ---------------------------------------------------------------------------
# The refusals that stand beside the type
# ---------------------------------------------------------------------------


def test_a_type_that_disagrees_with_the_kind_is_refused_before_the_handler_is_asked(
    world: World,
) -> None:
    world.write("a.md", "# fine\n")
    result = prepare(world, "a.md", xdg_mime=lambda p: "text/x-shellscript")
    refused_with(result, "text/x-shellscript")
    assert world.asked_default == []


def test_an_unknown_type_is_refused(world: World) -> None:
    world.write("a.md", "# fine\n")
    refused_with(prepare(world, "a.md", xdg_mime=lambda p: "application/octet-stream"), "type")


def test_no_answer_from_xdg_mime_is_a_refusal(world: World) -> None:
    world.write("a.md", "# fine\n")
    refused_with(prepare(world, "a.md", xdg_mime=lambda p: ""), "type")


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("run.md", "#!/bin/sh\necho\n"),
        ("entry.md", "[Desktop Entry]\nExec=x\n"),
        ("x.desktop", "[Desktop Entry]\n"),
        ("s.sh", "echo\n"),
    ],
)
def test_a_script_or_launcher_is_refused_whatever_xdg_calls_it(
    world: World, name: str, text: str
) -> None:
    world.write(name, text)
    assert isinstance(prepare(world, name), Refused)


def test_a_file_with_an_execute_bit_is_refused_even_when_it_reads_as_markdown(
    world: World,
) -> None:
    world.write("x.md", "# fine\n", 0o755)
    refused_with(prepare(world, "x.md"), "executable")


def test_the_handler_and_type_are_what_the_modal_shows(world: World) -> None:
    world.write("x.md", "# fine\n")
    ready = prepared(world, "x.md")
    assert (ready.mime, ready.handler, ready.kind.value, ready.size) == (
        "text/markdown",
        "viewer.desktop",
        "Markdown",
        len("# fine\n"),
    )
    assert world.asked_default == ["text/markdown"]


# ---------------------------------------------------------------------------
# The frame's side
# ---------------------------------------------------------------------------


class _Touched(AssertionError):
    pass


@contextmanager
def forbidden_system(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """
    Within the block every filesystem and process call the frame could make raises. It
    ends before the test does, so the test runner can use the system again.
    """

    def refuse(*args: object, **kwargs: object) -> None:
        raise _Touched("the frame thread touched the system")

    with monkeypatch.context() as patched:
        for owner, name in [
            (os, "stat"),
            (os, "lstat"),
            (os, "open"),
            (os, "readlink"),
            (os, "listdir"),
            (os, "scandir"),
            (os, "fstat"),
            (os.path, "realpath"),
            (os.path, "exists"),
            (subprocess, "Popen"),
            (subprocess, "run"),
        ]:
            patched.setattr(owner, name, refuse)
        yield


def test_peek_and_request_touch_neither_the_filesystem_nor_a_process(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = world.write("x.md")
    st = os.stat(real)
    context = world.context()
    ports = Ports(realpath=path_as_is, stat_path=lambda p: st, now=lambda: 0.0)
    files = LocalFiles(ports)
    fact = None
    with forbidden_system(monkeypatch):
        assert files.peek("x.md", context) is None
        assert files.request("x.md", context) is True
        deadline = time.monotonic() + 5
        while fact is None and time.monotonic() < deadline:
            fact = files.peek("x.md", context)
            time.sleep(0.002)
        assert files.drain() == ()
    assert fact is not None and fact.state is FactState.EXISTS
    assert fact.resolved == str(real)


def test_a_click_returns_before_its_job_runs_and_queues_exactly_one(world: World) -> None:
    world.write("x.md")
    started, release = threading.Event(), threading.Event()

    def blocking_open(path: str) -> int:
        started.set()
        assert release.wait(5)
        return shell_module._open_fd(path)

    files = LocalFiles(world.ports(open_fd=blocking_open))
    ticket = files.click("x.md", world.context())
    try:
        assert files._worker.outstanding == 1
        assert files.drain() == ()
        assert started.wait(5)
        assert files._worker.outstanding == 1
    finally:
        release.set()
    done = outcomes(files)
    assert [type(d) for d in done] == [PrepareDone]
    assert isinstance(done[0], PrepareDone) and done[0].ticket == ticket
    assert isinstance(done[0].result, Prepared)
    files.close()


def test_a_confirm_returns_before_its_job_runs_and_queues_exactly_one(world: World) -> None:
    world.write("x.md")
    block = threading.Event()
    calls: list[str] = []

    def slow_launch(argv: object) -> None:
        calls.append("launch")
        assert block.wait(5)

    files = LocalFiles(world.ports(launch=slow_launch))
    files.click("x.md", world.context())
    first = outcomes(files)[0]
    assert isinstance(first, PrepareDone) and isinstance(first.result, Prepared)
    ticket = files.confirm(first.result)
    try:
        assert files._worker.outstanding == 1
    finally:
        block.set()
    done = outcomes(files)[0]
    assert isinstance(done, LaunchDone) and done.ticket == ticket
    assert done.result == Launched(str(world.root / "x.md"))
    assert calls == ["launch"]
    files.close()


def test_a_job_that_raises_is_a_refusal_and_the_worker_goes_on(world: World) -> None:
    world.write("x.md")
    calls: list[int] = []

    def failing_first(fd: int) -> os.stat_result:
        calls.append(fd)
        if len(calls) == 1:
            raise RuntimeError("boom\nsecond line")
        return os.fstat(fd)

    files = LocalFiles(world.ports(fstat=failing_first))
    files.click("x.md", world.context())
    first = outcomes(files)[0]
    assert isinstance(first, PrepareDone)
    refused_with(first.result, "RuntimeError")
    assert isinstance(first.result, Refused) and "\n" not in first.result.reason
    files.click("x.md", world.context())
    second = outcomes(files)[0]
    assert isinstance(second, PrepareDone) and isinstance(second.result, Prepared)
    files.close()


def test_a_job_submitted_after_close_is_given_up_with_a_reason(world: World) -> None:
    files = LocalFiles(world.ports())
    files.close()
    files.click("x.md", world.context())
    done = files.drain()
    assert len(done) == 1 and isinstance(done[0], PrepareDone)
    refused_with(done[0].result, "closed")


# ---------------------------------------------------------------------------
# What is known without the disk
# ---------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _fact(state: FactState = FactState.EXISTS, at: float = 100.0, resolved: str = "/r/x") -> Fact:
    return Fact(state, resolved, "/r", "", at)


def test_a_positive_answer_is_kept_for_the_run() -> None:
    clock = _Clock()
    facts = shell_module._Facts(clock)
    context = make_context("/r", ["/r"], realpath=path_as_is)
    facts.put((context, "x"), _fact())
    clock.now += 10**7
    assert facts.get((context, "x")) is not None


@pytest.mark.parametrize("state", [FactState.MISSING, FactState.REFUSED, FactState.NOT_A_FILE])
def test_a_negative_answer_expires_after_ten_seconds(state: FactState) -> None:
    clock = _Clock()
    facts = shell_module._Facts(clock)
    context = make_context("/r", ["/r"], realpath=path_as_is)
    facts.put((context, "x"), _fact(state, at=clock.now))
    clock.now += NEGATIVE_TTL - 0.1
    assert facts.get((context, "x")) is not None
    clock.now += 0.1
    assert facts.get((context, "x")) is None


def test_the_map_holds_at_most_512_and_drops_the_one_held_longest() -> None:
    clock = _Clock()
    facts = shell_module._Facts(clock)
    context = make_context("/r", ["/r"], realpath=path_as_is)
    for n in range(FACTS_MAX):
        facts.put((context, str(n)), _fact(resolved=f"/r/{n}"))
    facts.put((context, "new"), _fact())
    assert facts.get((context, "0")) is None
    assert facts.get((context, "1")) is not None
    assert facts.get((context, "new")) is not None
    assert len(facts._entries) == FACTS_MAX


def test_looking_at_an_answer_does_not_make_it_the_last_to_go() -> None:
    """
    The frame peeks at what it draws every frame. If that kept an answer, the drawn
    ones would stay and the ones not drawn would go, for the next view to ask again.
    """
    facts = shell_module._Facts(_Clock())
    context = make_context("/r", ["/r"], realpath=path_as_is)
    for n in range(FACTS_MAX):
        facts.put((context, str(n)), _fact(resolved=f"/r/{n}"))
    for _ in range(3):
        assert facts.get((context, "0")) is not None
    facts.put((context, "new"), _fact())
    assert facts.get((context, "0")) is None, "peeking did not move it"


def test_an_answer_pushed_out_to_make_room_does_not_move_the_version() -> None:
    facts = shell_module._Facts(_Clock())
    context = make_context("/r", ["/r"], realpath=path_as_is)
    for n in range(FACTS_MAX):
        facts.put((context, str(n)), _fact(resolved=f"/r/{n}"))
    version = facts.version
    facts.put((context, "refused"), _fact(FactState.REFUSED))
    assert facts.get((context, "0")) is None, "one was pushed out"
    assert facts.version == version, "pushing it out, and a first answer that shows nothing"
    facts.put((context, "not a file"), _fact(FactState.NOT_A_FILE))
    assert facts.version == version
    facts.put((context, "there"), _fact(FactState.EXISTS))
    assert facts.version == version + 1, "a first answer that says a file is there is news"


def test_the_version_changes_only_when_an_answer_does() -> None:
    facts = shell_module._Facts(_Clock())
    context = make_context("/r", ["/r"], realpath=path_as_is)
    key = (context, "x")
    start = facts.version
    facts.put(key, _fact(FactState.MISSING))
    assert facts.version == start + 1
    facts.put(key, _fact(FactState.MISSING, at=105.0))
    assert facts.version == start + 1
    facts.put(key, _fact(FactState.EXISTS))
    assert facts.version == start + 2
    facts.drop(key)
    assert facts.version == start + 3
    facts.drop(key)
    assert facts.version == start + 3


def test_a_click_is_served_before_five_hundred_queued_facts(world: World) -> None:
    world.write("x.md")
    for n in range(500):
        world.write(f"f{n}.md")
    held, release = threading.Event(), threading.Event()
    looked: list[str] = []

    def slow_stat(path: str) -> os.stat_result:
        looked.append(path)
        held.set()
        assert release.wait(10)
        return os.stat(path)

    files = LocalFiles(world.ports(stat_path=slow_stat))
    context = world.context()
    try:
        for n in range(500):
            files.new_sweep()
            files.request(f"f{n}.md", context)
        assert held.wait(5), "the looks have begun and are held"
        files.click("x.md", context)
        done = outcomes(files, timeout=5.0)
        assert isinstance(done[0], PrepareDone) and isinstance(done[0].result, Prepared)
        assert len(looked) == 1, "the click did not wait for one of the others"
        confirmed = files.confirm(done[0].result)
        assert [o.ticket for o in outcomes(files, timeout=5.0)] == [confirmed]
        assert world.launched == [["xdg-open", str(world.root / "x.md")]]
    finally:
        release.set()
        files.close()


def test_a_look_that_never_returns_does_not_hold_the_exit(world: World) -> None:
    world.write("x.md")
    held, release = threading.Event(), threading.Event()

    def hung(path: str) -> os.stat_result:
        held.set()
        release.wait(30)
        return os.stat(path)

    files = LocalFiles(world.ports(stat_path=hung))
    files.request("x.md", world.context())
    assert held.wait(5)
    started = time.monotonic()
    try:
        files.close(timeout=0.5)
        assert time.monotonic() - started < 3
    finally:
        release.set()


def test_the_requests_of_a_frame_are_bounded_across_every_view_that_reads_in_it(
    world: World,
) -> None:
    files = LocalFiles(world.ports())
    context = world.context()
    asked = 0
    for view in range(4):
        for n in range(SWEEP_LIMIT):
            asked += files.request(f"v{view}-{n}.md", context)
    assert asked == SWEEP_LIMIT
    files.new_sweep()
    assert files.request("another.md", context) is True
    files.close()


def test_a_sweep_asks_for_at_most_sixty_four_and_the_next_sweep_asks_again(world: World) -> None:
    files = LocalFiles(world.ports())
    context = world.context()
    first = [files.request(f"f{n}.md", context) for n in range(SWEEP_LIMIT + 6)]
    assert first == [True] * SWEEP_LIMIT + [False] * 6
    files.new_sweep()
    assert files.request(f"f{SWEEP_LIMIT}.md", context) is True
    files.close()


def test_a_destination_already_asked_for_is_not_asked_twice(world: World) -> None:
    files = LocalFiles(world.ports())
    context = world.context()
    assert files.request("f.md", context) is True
    assert files.request("f.md", context) is False
    files.close()


def test_the_worker_finds_a_file_a_missing_one_and_a_refused_one(world: World) -> None:
    world.write("here.md")
    (world.root / "sub").mkdir()
    files = LocalFiles(world.ports())
    context = world.context()
    wanted = ["here.md", "gone.md", "../outside/x.md", "sub"]
    for destination in wanted:
        files.request(destination, context)
    deadline = time.monotonic() + 5
    while any(files.peek(d, context) is None for d in wanted) and time.monotonic() < deadline:
        time.sleep(0.002)
    states = [(f.state if (f := files.peek(d, context)) else None) for d in wanted]
    assert states == [
        FactState.EXISTS,
        FactState.MISSING,
        FactState.REFUSED,
        FactState.NOT_A_FILE,
    ]
    files.close()


def test_a_click_that_fails_drops_the_positive_answer_it_was_made_from(world: World) -> None:
    path = world.write("x.md")
    files = LocalFiles(world.ports())
    context = world.context()
    files.request("x.md", context)
    deadline = time.monotonic() + 5
    while files.peek("x.md", context) is None and time.monotonic() < deadline:
        time.sleep(0.002)
    assert files.peek("x.md", context) is not None
    before = files.version
    path.unlink()
    files.click("x.md", context)
    done = outcomes(files)[0]
    assert isinstance(done, PrepareDone) and isinstance(done.result, Refused)
    assert files.peek("x.md", context) is None
    assert files.version > before
    files.close()


def test_an_answer_for_one_context_is_not_an_answer_for_another(world: World) -> None:
    world.write("x.md")
    files = LocalFiles(world.ports())
    attended = world.context()
    unattended = world.context(unattended=True)
    files.request("x.md", attended)
    deadline = time.monotonic() + 5
    while files.peek("x.md", attended) is None and time.monotonic() < deadline:
        time.sleep(0.002)
    assert files.peek("x.md", unattended) is None
    files.close()


def test_the_numbers_the_design_names_are_the_numbers_held() -> None:
    assert (NEGATIVE_TTL, FACTS_MAX, SWEEP_LIMIT) == (10.0, 512, 64)
    assert shell_module.COPY_MAX_AGE == 24 * 60 * 60
    assert (Ports().head_size, Ports().copy_cap) == (64 * 1024, 64 * 1024 * 1024)
