"""
The pure core of a local-file link: what a destination means, where it may point, what a
file is, and what a click does. Every refusal here is named for the hazard it stops.

Nothing in these tests touches a real filesystem or starts a program. The resolver is a
table of symlinks (``Tree``); the real-filesystem swaps, FIFOs and descriptors belong to
the shell's tests.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import re
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from pptmstr import links, localfiles
from pptmstr.localfiles import (
    Action,
    Handoff,
    Kind,
    LinkContext,
    LocalRef,
    Mode,
    Placed,
    Refused,
    bare_candidates,
    bare_ref,
    classify,
    copy_name,
    decide,
    handoff_refusal,
    launch_path_refusal,
    make_context,
    mime_refusal,
    parse,
    place,
    under_roots,
    with_csp,
)

HOME = "/home/op"


class Tree:
    """
    A resolver over a table of symlinks, applied component by component as the kernel
    does: ``..`` goes up from where the links so far have led, and a link followed more
    than forty times is a loop, which is None.
    """

    def __init__(self, links: dict[str, str] | None = None) -> None:
        self.links = links or {}
        self.asked: list[str] = []
        self.roots_given: list[tuple[str, ...] | None] = []

    def __call__(self, path: str, roots: tuple[str, ...] | None = None) -> str | None:
        self.asked.append(path)
        self.roots_given.append(roots)
        pending = [part for part in path.split("/") if part and part != "."]
        done: list[str] = []
        hops = 0
        while pending:
            part = pending.pop(0)
            if part == "..":
                if done:
                    done.pop()
                continue
            here = "/" + "/".join([*done, part])
            if here in self.links:
                hops += 1
                if hops > 40:
                    return None
                target = self.links[here]
                if target.startswith("/"):
                    done = []
                pending = [p for p in target.split("/") if p and p != "."] + pending
                continue
            done.append(part)
        return "/" + "/".join(done)


def context(
    realpath: Callable[[str, tuple[str, ...] | None], str | None] | None = None,
    *,
    base: str | None = "/work/proj",
    roots: tuple[str, ...] = ("/work/proj", "/work/sibling"),
    unattended: bool = False,
    unattended_roots: tuple[str, ...] = ("/work/proj",),
    denied: tuple[str, ...] = (f"{HOME}/.ssh", f"{HOME}/.aws"),
    unattended_regions: tuple[str, ...] = (),
) -> LinkContext:
    return make_context(
        base,
        roots,
        realpath or Tree(),
        unattended=unattended,
        unattended_roots=unattended_roots,
        denied=denied,
        unattended_regions=unattended_regions,
        home=HOME,
    )


def ref(path: str, line: int | None = None) -> LocalRef:
    return LocalRef(path=path, line=line)


def placed(path: str, resolved: str | None = None) -> Placed:
    return Placed(ref=ref(path), resolved=resolved or path, root="/work/proj")


def refusal(result: object) -> str:
    assert isinstance(result, Refused), result
    return result.reason


# ---------------------------------------------------------------------------
# The core is pure
# ---------------------------------------------------------------------------


def test_the_core_imports_nothing_that_can_touch_the_disk_a_process_or_the_clock() -> None:
    tree = ast.parse(Path(inspect.getsourcefile(localfiles) or "").read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import brings pptmstr's log and its clock"
            imported.add((node.module or "").split(".")[0])
    forbidden = {
        "os",
        "posixpath",
        "ntpath",
        "subprocess",
        "time",
        "datetime",
        "threading",
        "socket",
        "shutil",
        "tempfile",
        "glob",
        "io",
        "sys",
        "pptmstr",
    }
    assert imported & forbidden == set()


def test_the_constants_it_shares_with_links_are_the_ones_links_holds() -> None:
    assert localfiles.MAX_LENGTH == links.MAX_LENGTH
    assert localfiles._REFUSED_CATEGORIES == links._REFUSED_CATEGORIES


def test_a_resolver_that_raises_is_a_refusal_and_not_an_exception() -> None:
    for error in (OSError("x"), ValueError("embedded null byte"), RuntimeError("loop")):

        def raises(
            path: str, roots: tuple[str, ...] | None = None, error: Exception = error
        ) -> str | None:
            raise error

        assert isinstance(place(ref("/work/proj/a"), context(), raises, HOME), Refused)


# ---------------------------------------------------------------------------
# parse: what is claimed
# ---------------------------------------------------------------------------

CLAIMED = [
    ("file:///home/w/x.md", LocalRef("/home/w/x.md")),
    ("FILE:///home/w/x.md", LocalRef("/home/w/x.md")),
    ("file://localhost/home/w/x.md", LocalRef("/home/w/x.md")),
    ("file:/home/w/x.md", LocalRef("/home/w/x.md")),
    ("file:///home/w/x.md#L12", LocalRef("/home/w/x.md", 12)),
    ("docs/guide.html", LocalRef("docs/guide.html")),
    ("/abs/x.md", LocalRef("/abs/x.md")),
    ("~/notes/x.md", LocalRef("~/notes/x.md")),
    ("../x.md", LocalRef("../x.md")),
    ("./x.md", LocalRef("./x.md")),
    ("README.md:12", LocalRef("README.md", 12)),
    ("a.py:12:3", LocalRef("a.py", 12, None, 3)),
    ("pptmstr/links.py:103", LocalRef("pptmstr/links.py", 103)),
    ("a.py#L12", LocalRef("a.py", 12)),
    ("a.py#L12-L20", LocalRef("a.py", 12, 20)),
    ("a.py#L12-20", LocalRef("a.py", 12, 20)),
    ("a.py#L12C3", LocalRef("a.py", 12, None, 3)),
    ("a.py#L12C3-L20C5", LocalRef("a.py", 12, 20, 3)),
    ("a.py:0", LocalRef("a.py")),
    ("a.py#L0", LocalRef("a.py")),
    ("a.py:1000000000", LocalRef("a.py", 10**9)),
    ("javascript:12", LocalRef("javascript", 12)),
    ("a%20b.md", LocalRef("a b.md")),
    ("a b.md", LocalRef("a b.md")),
    ("caf%C3%A9.md", LocalRef("café.md")),
    ("a%23b.md", LocalRef("a#b.md")),
    ("a%3F.md", LocalRef("a?.md")),
    ("a%252e.md", LocalRef("a%2e.md")),
    ("a/docs/x:y.md", LocalRef("a/docs/x:y.md")),
    ("[id].tsx", LocalRef("[id].tsx")),
    ("file:///a%2Fb.md", LocalRef("/a/b.md")),
]


@pytest.mark.parametrize(("destination", "expected"), CLAIMED)
def test_a_destination_that_names_a_file_is_claimed_as_that_path_and_line(
    destination: str, expected: LocalRef
) -> None:
    assert parse(destination) == expected


NOT_OURS = [
    "",
    "https://example.com",
    "http://example.com:8080/a",
    "HTTPS://EXAMPLE.COM/",
    "mailto:a@b.example",
    "javascript:alert(1)",
    "JaVaScRiPt:alert(1)",
    "vscode://file/x",
    "slack://open",
    "ms-msdt:/id",
    "C:\\x",
    "C:/x",
    "#install",
    ":12",
    "#L12",
]


@pytest.mark.parametrize("destination", NOT_OURS)
def test_a_destination_with_a_scheme_or_no_path_is_left_to_links(destination: str) -> None:
    assert parse(destination) is None


def test_parse_is_total_over_whatever_it_is_given() -> None:
    odd = [
        "\x00",
        "\ud800",
        "%",
        "%%",
        "%zz",
        "%e",
        "#",
        "##",
        "?",
        ":",
        "::",
        ":::1",
        "file:#",
        "file:?",
    ]
    odd += [
        "a:" * 50,
        "%" * 3000,
        "\u202e" * 5,
        "file:" + "/" * 100,
        "a#L" + "9" * 40,
        "a:" + "9" * 40,
    ]
    for destination in odd:
        assert parse(destination) is None or isinstance(parse(destination), (LocalRef, Refused))


def test_javascript_with_a_line_is_a_file_and_javascript_with_code_is_not_claimed() -> None:
    assert parse("javascript:12") == LocalRef("javascript", 12)
    assert parse("javascript:alert(1)") is None
    assert links.followable("javascript:alert(1)") is not None


REFUSED = [
    ("file://otherhost/x", "not this machine"),
    ("file://evil.example/x", "not this machine"),
    ("file:////x", "network share"),
    ("file:///x?q=1", "query"),
    ("file:///x#L.", "not a line"),
    ("file:///x#", "not a line"),
    ("file:///x#L12-L3", "backwards"),
    ("file:///", "no file"),
    ("file://", "no file"),
    ("file:", "not an absolute path"),
    ("file:x", "not an absolute path"),
    ("file:///x/", "directory"),
    ("file:///x/..", "directory"),
    ("~root/x", "~user"),
    ("~", "~user"),
    ("~/", "directory"),
    ("$HOME/x", "variable"),
    ("//host/x", "network share"),
    ("\\\\host\\s", "backslash"),
    ("a\\b.md", "backslash"),
    ("-rf", "option"),
    ("-x/y.md", "option"),
    ("a/*.md", "glob"),
    ("a.md?plain=1", "query"),
    ("a.py#L12#L13", "not a line"),
    ("docs/guide.md#install#more", "not a line"),
    ("docs/guide.md#a%20b", "not a line"),
    ("docs/guide.md#a.b", "not a line"),
    ("docs/guide.md#a/b", "not a line"),
    ("docs/guide.md#a b", "not a line"),
    ("docs/guide.md#a+b", "not a line"),
    ("docs/guide.md#a:b", "not a line"),
    ("docs/guide.md#a(1)", "not a line"),
    ("docs/guide.md#!top", "not a line"),
    ("docs/guide.md#" + "a" * 129, "not a line"),
    ("docs/guide.md#caf\u00e9", "not a line"),
    ("/", "no file"),
    ("///", "no file"),
    ("a/", "directory"),
    ("a/.", "directory"),
    ("a/..", "directory"),
    ("a.py#L20-L12", "backwards"),
]


@pytest.mark.parametrize(("destination", "why"), REFUSED)
def test_a_destination_that_is_not_followed_is_claimed_and_refused_with_a_reason(
    destination: str, why: str
) -> None:
    assert why in refusal(parse(destination))


@pytest.mark.parametrize(
    "destination",
    [
        "docs/guide.md#install",
        "file:///work/docs/guide.md#install",
        "docs/guide.md#a_b-C9",
        "docs/guide.md#l12",
        "docs/guide.md#L",
        "docs/guide.md#L12C",
        "docs/guide.md#" + "a" * 128,
    ],
)
def test_a_plain_anchor_is_the_documents_business_so_the_file_is_opened_without_a_line(
    destination: str,
) -> None:
    found = parse(destination)
    assert isinstance(found, LocalRef), found
    assert found.path.endswith("docs/guide.md")
    assert (found.line, found.end_line, found.column) == (None, None, None)


def test_a_line_fragment_is_still_read_as_a_line_and_not_dropped_as_an_anchor() -> None:
    assert parse("a.py#L12") == LocalRef("a.py", 12)
    assert parse("a.py#L12-L20") == LocalRef("a.py", 12, 20)
    assert "backwards" in refusal(parse("a.py#L20-L12"))


def test_a_name_longer_than_a_filesystem_allows_is_refused() -> None:
    assert "longer than 255 bytes" in refusal(parse("a/" + "x" * 600 + ".md"))
    assert isinstance(parse("a/" + "x" * 255), LocalRef)
    assert isinstance(parse("a/" + "é" * 128), Refused), "255 bytes is not 255 characters"


def test_a_destination_longer_than_the_link_bound_is_refused_whatever_it_names() -> None:
    long = "a/" * (links.MAX_LENGTH // 2) + "b.md"
    assert "longer than" in refusal(parse(long))
    assert "longer than" in refusal(parse("file:///" + long))
    assert parse("https://x/" + "a" * links.MAX_LENGTH) is None


@pytest.mark.parametrize(
    "destination",
    ["a%0Ab.md", "a%00b.md", "a%E2%80%AEb.md", "a%C2%A0b.md", "a%09b.md", "a%E2%80%8Bb.md"],
)
def test_an_encoded_control_bidi_or_separator_is_refused_after_the_decode(
    destination: str,
) -> None:
    # The same destinations pass the encoded check `links.followable` makes on a URL,
    # which is why the decoded text has to be checked again.
    assert links.followable("https://example.com/" + destination) is None
    assert "decoded path contains" in refusal(parse(destination))
    assert "decoded path contains" in refusal(parse("file:///" + destination))


@pytest.mark.parametrize("destination", ["a\nb.md", "a\u202eb.md", "a\u00a0b.md", "a\tb.md"])
def test_a_written_control_bidi_or_separator_is_refused(destination: str) -> None:
    assert "the destination contains" in refusal(parse(destination))


def test_a_lone_surrogate_is_refused() -> None:
    assert "U+D800" in refusal(parse("a\ud800b.md"))


def test_percent_encoding_that_is_not_utf8_is_refused_and_not_replaced() -> None:
    assert "not UTF-8" in refusal(parse("a%FFb.md"))
    assert "not UTF-8" in refusal(parse("file:///a%C3.md"))


def test_the_decode_is_made_once() -> None:
    assert parse("a%252e%252e/b.md") == LocalRef("a%2e%2e/b.md")
    assert parse("%2e%2e/b.md") == LocalRef("../b.md"), "once, and the path is the one shown"


def test_an_encoded_slash_cannot_hide_a_leading_double_slash_or_a_dash() -> None:
    assert "network share" in refusal(parse("%2F%2Fhost/x"))
    assert "option" in refusal(parse("%2Drf"))
    assert "~user" in refusal(parse("%7Eroot/x"))


def test_an_encoded_hash_or_question_mark_is_part_of_the_name_and_not_a_fragment() -> None:
    assert parse("a%23L12.md") == LocalRef("a#L12.md")
    assert parse("file:///a%3Fq.md") == LocalRef("/a?q.md")


def test_a_destination_this_core_claims_is_never_one_links_would_follow() -> None:
    for destination, _ in CLAIMED:
        assert links.followable(destination) is not None, destination


def test_links_still_refuses_what_this_gate_claims() -> None:
    assert links.followable("file:///etc/passwd") is not None
    assert links.followable("a/b.md") is not None
    assert "file:" in str(links.followable("file:///etc/passwd"))
    assert parse("file:///etc/passwd") == LocalRef("/etc/passwd")
    assert parse("a/b.md") == LocalRef("a/b.md")


# ---------------------------------------------------------------------------
# place
# ---------------------------------------------------------------------------


def test_a_relative_path_is_joined_to_the_base() -> None:
    result = place(ref("docs/a.md"), context(), Tree(), HOME)
    assert result == Placed(ref("docs/a.md"), "/work/proj/docs/a.md", "/work/proj")


def test_a_relative_path_with_no_base_is_refused() -> None:
    assert "no folder to start from" in refusal(
        place(ref("docs/a.md"), context(base=None), Tree(), HOME)
    )


def test_an_absolute_path_needs_no_base() -> None:
    assert isinstance(place(ref("/work/sibling/a.md"), context(base=None), Tree(), HOME), Placed)


def test_home_is_read_against_the_home_it_is_given() -> None:
    inside = context(roots=(HOME,))
    assert place(ref("~/n.md"), inside, Tree(), HOME) == Placed(ref("~/n.md"), f"{HOME}/n.md", HOME)
    bare = LinkContext(base=None, roots=(HOME,))
    assert "no home" in refusal(place(ref("~/n.md"), bare, Tree(), None))
    assert "no home" in refusal(place(ref("~/n.md"), bare, Tree(), "home/op"))
    assert "no home" in refusal(place(ref("~/n.md"), bare, Tree(), ""))


def test_home_is_the_contexts_when_place_is_not_given_one() -> None:
    inside = context(roots=(HOME,))
    assert inside.home == HOME
    assert place(ref("~/n.md"), inside, Tree()) == Placed(ref("~/n.md"), f"{HOME}/n.md", HOME)
    assert "outside" in refusal(place(ref("~/n.md"), inside, Tree(), "/home/other"))


def test_a_path_that_climbs_out_of_the_base_is_refused() -> None:
    assert "outside" in refusal(place(ref("../elsewhere/a.md"), context(), Tree(), HOME))
    assert "outside" in refusal(place(ref("a/../../../etc/passwd"), context(), Tree(), HOME))


def test_dot_dot_is_resolved_after_the_symlinks_before_it_and_not_folded() -> None:
    # `a/../x` read lexically is `x` in the project. The kernel follows `a` first, so it is
    # `/etc/../x`'s parent: the directory above where `a` leads.
    tree = Tree({"/work/proj/a": "/etc/deep"})
    result = place(ref("a/../x"), context(tree), tree, HOME)
    assert "outside" in refusal(result)
    assert tree("/work/proj/a/../x") == "/etc/x"


def test_a_symlink_inside_a_root_that_leads_outside_is_refused() -> None:
    tree = Tree({"/work/proj/link": "/etc/passwd"})
    assert "outside" in refusal(place(ref("link"), context(tree), tree, HOME))


def test_a_symlink_that_leads_to_another_place_inside_a_root_is_allowed() -> None:
    tree = Tree({"/work/proj/link": "/work/sibling/real.md"})
    result = place(ref("link"), context(tree), tree, HOME)
    assert result == Placed(ref("link"), "/work/sibling/real.md", "/work/sibling")


def test_a_symlink_loop_is_unplaceable_and_not_placed() -> None:
    tree = Tree({"/work/proj/a": "/work/proj/b", "/work/proj/b": "/work/proj/a"})
    assert "loop" in refusal(place(ref("a"), context(tree), tree, HOME))
    assert "loop" in refusal(place(ref("a/x.md"), context(tree), tree, HOME))


def test_a_root_that_is_a_symlink_is_resolved_before_the_comparison() -> None:
    tree = Tree({"/work/current": "/work/proj-2"})
    inside = context(tree, roots=("/work/current",))
    assert inside.roots == ("/work/proj-2",)
    result = place(ref("/work/current/a.md"), inside, tree, HOME)
    assert result == Placed(ref("/work/current/a.md"), "/work/proj-2/a.md", "/work/proj-2")


def test_a_base_that_is_a_symlink_is_resolved_and_a_relative_answer_grants_nothing() -> None:
    tree = Tree({"/work/current": "/work/proj"})
    assert context(tree, base="/work/current").base == "/work/proj"
    assert context(tree, base="/work/loop-less/../x").base == "/work/x"
    relative = make_context("/work/proj", ("/work/proj",), lambda path, roots: "relative")
    assert relative.base is None
    assert relative.roots == ()


def test_a_root_that_cannot_be_resolved_grants_nothing() -> None:
    tree = Tree({"/work/loop": "/work/loop"})
    inside = context(tree, roots=("/work/loop", "/work/proj"))
    assert inside.roots == ("/work/proj",)


def test_a_sibling_whose_name_starts_with_the_root_is_not_under_it() -> None:
    assert "outside" in refusal(place(ref("/work/proj-evil/a.md"), context(), Tree(), HOME))
    assert "outside" in refusal(place(ref("/work/proj.md"), context(), Tree(), HOME))
    assert isinstance(place(ref("/work/proj/a.md"), context(), Tree(), HOME), Placed)
    assert isinstance(place(ref("/work/proj"), context(), Tree(), HOME), Placed)


def test_a_credential_path_is_refused_even_when_home_is_a_root() -> None:
    inside = context(roots=(HOME,))
    for path in (
        f"{HOME}/.ssh/id_ed25519",
        f"{HOME}/.ssh",
        f"{HOME}/.aws/credentials",
        "~/.ssh/id_ed25519",
    ):
        assert "credentials" in refusal(place(ref(path), inside, Tree(), HOME)), path
    assert isinstance(place(ref("~/.sshrc"), inside, Tree(), HOME), Placed), "components"


def test_a_symlink_to_a_credential_file_is_refused_as_the_file_it_is() -> None:
    tree = Tree({f"{HOME}/notes.md": f"{HOME}/.ssh/id_ed25519"})
    inside = context(tree, roots=(HOME,))
    assert "credentials" in refusal(place(ref("~/notes.md"), inside, tree, HOME))


def test_a_credential_path_that_is_itself_a_symlink_is_refused_by_both_names() -> None:
    tree = Tree({f"{HOME}/.ssh": "/vault/ssh"})
    inside = context(tree, roots=(HOME, "/vault"))
    assert "credentials" in refusal(place(ref("/vault/ssh/id"), inside, tree, HOME))
    assert "credentials" in refusal(place(ref("~/.ssh/id"), inside, tree, HOME))


@pytest.mark.parametrize("path", ["/proc/self/environ", "/dev/zero", "/sys/kernel/x", "/proc"])
def test_the_kernels_own_files_are_refused_even_under_a_root_of_slash(path: str) -> None:
    assert "is not opened" in refusal(place(ref(path), context(roots=("/",)), Tree(), HOME))


def test_a_path_in_the_kernels_files_reached_through_a_symlink_is_refused() -> None:
    tree = Tree({"/work/proj/env": "/proc/self/environ"})
    assert "is not opened" in refusal(place(ref("env"), context(tree, roots=("/",)), tree, HOME))


def test_a_path_with_a_nul_is_refused_and_asks_nothing_of_the_resolver() -> None:
    tree = Tree()
    inside = context(tree)
    tree.asked.clear()
    assert "NUL" in refusal(place(ref("a\x00b"), inside, tree, HOME))
    assert tree.asked == []


def test_an_unplaced_resolver_answer_is_refused_if_it_is_not_absolute() -> None:
    assert isinstance(place(ref("a"), context(), lambda p, r: "relative", HOME), Refused)
    assert isinstance(place(ref("a"), context(), lambda p, r: None, HOME), Refused)


def test_the_roots_of_an_unattended_session_are_its_own_narrower_list() -> None:
    wide = context(unattended=False)
    narrow = context(unattended=True)
    assert isinstance(place(ref("/work/sibling/a.md"), wide, Tree(), HOME), Placed)
    assert "unattended" in refusal(place(ref("/work/sibling/a.md"), narrow, Tree(), HOME))
    assert isinstance(place(ref("/work/proj/a.md"), narrow, Tree(), HOME), Placed)


def test_an_unattended_context_with_no_narrow_roots_opens_nothing() -> None:
    nothing = context(unattended=True, unattended_roots=())
    assert "outside" in refusal(place(ref("/work/proj/a.md"), nothing, Tree(), HOME))


def test_under_roots_is_the_one_rule_the_descriptors_path_is_held_to() -> None:
    inside = context()
    assert under_roots("/work/proj/a.md", inside) is None
    assert "outside" in str(under_roots("/work/proj-evil/a.md", inside))
    assert "credentials" in str(under_roots(f"{HOME}/.ssh/id", context(roots=(HOME,))))
    assert "is not opened" in str(under_roots("/proc/self/environ", context(roots=("/",))))
    assert "not resolved" in str(under_roots("/work/proj/../../etc/passwd", inside))
    assert "not resolved" in str(under_roots("work/proj/a.md", inside))


@pytest.mark.parametrize(
    "written",
    [
        "/net/attacker.example/x.md",
        "/afs/cell.example/x.md",
        "../../../../net/x",
        "../../../../net/x.md",
        "/work/proj/../../net/x.md",
        "/work/proj/a/../../../net/x.md",
        "/work/proj-evil/a.md",
        "/work//..//net/x.md",
        "~/notes/x.md",
        "/",
        "/work",
    ],
)
def test_a_path_lexically_outside_every_root_is_never_put_to_the_resolver(written: str) -> None:
    tree = Tree()
    inside = context(tree)
    tree.asked.clear()
    result = place(ref(written), inside, tree, HOME)
    assert "outside every root" in refusal(result)
    assert tree.asked == [], "the resolver lstats every component, and so reaches the network"


def test_the_prefilter_asks_the_unattended_roots_for_an_unattended_context() -> None:
    tree = Tree()
    unwatched = context(tree, unattended=True)
    tree.asked.clear()
    assert "outside every root" in refusal(place(ref("/work/sibling/a.md"), unwatched, tree, HOME))
    assert tree.asked == []
    assert isinstance(place(ref("/work/proj/a.md"), unwatched, tree, HOME), Placed)
    assert tree.asked == ["/work/proj/a.md"]


def test_a_path_lexically_under_a_root_is_resolved_with_the_roots_in_force() -> None:
    tree = Tree()
    inside = context(tree)
    tree.asked.clear()
    tree.roots_given.clear()
    result = place(ref("sub/../a.md"), inside, tree, HOME)
    assert result == Placed(ref("sub/../a.md"), "/work/proj/a.md", "/work/proj")
    assert tree.asked == ["/work/proj/sub/../a.md"]
    assert tree.roots_given == [("/work/proj", "/work/sibling")]
    tree = Tree()
    unwatched = context(tree, unattended=True)
    tree.roots_given.clear()
    place(ref("a.md"), unwatched, tree, HOME)
    assert tree.roots_given == [("/work/proj",)]


def test_a_dot_dot_that_a_symlink_would_redirect_into_a_root_is_still_resolved_physically() -> None:
    tree = Tree({"/work/proj/a": "/etc/deep"})
    inside = context(tree)
    tree.asked.clear()
    assert "outside" in refusal(place(ref("a/../x"), inside, tree, HOME))
    assert tree.asked == ["/work/proj/a/../x"]


def test_a_root_written_through_a_symlink_admits_its_written_and_its_resolved_form() -> None:
    tree = Tree({"/work/current": "/work/proj-2"})
    inside = context(tree, roots=("/work/current",))
    assert isinstance(place(ref("/work/current/a.md"), inside, tree, HOME), Placed)
    assert isinstance(place(ref("/work/proj-2/a.md"), inside, tree, HOME), Placed)
    # The resolver is told both spellings, so it can follow either without leaving.
    seen = tree.roots_given[-1]
    assert seen is not None and {"/work/current", "/work/proj-2"} <= set(seen)
    tree.asked.clear()
    assert "outside every root" in refusal(place(ref("/work/other/a.md"), inside, tree, HOME))
    assert tree.asked == []


def test_a_symlink_from_outside_every_root_into_one_is_refused_without_a_lookup() -> None:
    tree = Tree({"/home/op/shortcut": "/work/proj"})
    inside = context(tree)
    tree.asked.clear()
    result = place(ref("/home/op/shortcut/a.md"), inside, tree, HOME)
    assert "outside every root" in refusal(result)
    assert tree.asked == []


def test_make_context_resolves_its_own_paths_unbounded() -> None:
    tree = Tree()
    context(tree)
    assert tree.asked and all(given is None for given in tree.roots_given)


def test_a_context_that_was_not_made_resolved_fails_closed() -> None:
    by_hand = LinkContext(base="/work/current", roots=("/work/current",))
    assert "outside" in str(under_roots("/work/proj-2/a.md", by_hand))


# ---------------------------------------------------------------------------
# classify
# ---------------------------------------------------------------------------

ELF = b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 56
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF"
GIF = b"GIF89a\x01\x00\x01\x00"
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 "
HTML = b"<!doctype html><title>t</title>"
SCRIPT = b"#!/bin/sh\necho hi\n"
DESKTOP = b"[Desktop Entry]\nType=Application\nExec=/bin/sh\n"

NAMED = [
    ("a.md", b"# t\n", Kind.MARKDOWN),
    ("a.markdown", b"# t\n", Kind.MARKDOWN),
    ("A.MD", b"# t\n", Kind.MARKDOWN),
    ("a.html", HTML, Kind.HTML),
    ("a.HTM", HTML, Kind.HTML),
    ("a.xhtml", b"<?xml version='1.0'?><html/>", Kind.HTML),
    ("a.html", b"\xef\xbb\xbf  \n<html>", Kind.HTML),
    ("a.svg", b"<svg xmlns='x'/>", Kind.SVG),
    ("a.png", PNG, Kind.PNG),
    ("a.jpg", JPEG, Kind.JPEG),
    ("a.JPEG", JPEG, Kind.JPEG),
    ("a.gif", GIF, Kind.GIF),
    ("a.webp", WEBP, Kind.WEBP),
    ("a.pdf", PDF, Kind.PDF),
    ("a.py", b"print(1)\n", Kind.TEXT),
    ("a.txt", b"", Kind.TEXT),
    ("Makefile", b"all:\n", Kind.TEXT),
    ("LICENSE", b"MIT\n", Kind.TEXT),
    ("noext", b"\xc3\xa9", Kind.TEXT),
    ("dir/a.html", HTML, Kind.HTML),
    ("a.md.txt", b"x", Kind.TEXT),
]


@pytest.mark.parametrize(("name", "head", "kind"), NAMED)
def test_a_name_proposes_a_kind_and_the_bytes_confirm_it(
    name: str, head: bytes, kind: Kind
) -> None:
    assert classify(name, head) is kind


@pytest.mark.parametrize("name", ["a.md", "a.txt", "a.html", "a.pdf", "a.png", "a", "a.svg"])
def test_an_executable_whatever_its_name_says_is_never_a_document(name: str) -> None:
    assert classify(name, ELF) is Kind.PROGRAM


@pytest.mark.parametrize(
    "magic",
    [b"MZ\x90\x00", b"\xfe\xed\xfa\xce", b"\xcf\xfa\xed\xfe\x07", b"\xca\xfe\xba\xbe"],
)
def test_other_executable_formats_are_named_as_programs(magic: bytes) -> None:
    assert classify("a.md", magic + b"\x00\x00") is Kind.PROGRAM


def test_a_script_named_html_is_text_and_not_an_html_page() -> None:
    assert classify("a.html", SCRIPT) is Kind.TEXT
    assert classify("a.svg", SCRIPT) is Kind.TEXT


def test_a_desktop_entry_named_html_is_text_and_not_an_html_page() -> None:
    assert classify("e.html", DESKTOP) is Kind.TEXT


@pytest.mark.parametrize(
    "name",
    [
        "a.desktop",
        "a.DESKTOP",
        "a.sh",
        "x/y/run.bash",
        "a.command",
        "a.jar",
        "a.AppImage",
        "a.lnk",
        "a.url",
        "a.docm",
        "a.deb",
        "a.rpm",
        "a.exe",
        "a.hta",
        "a.run",
        "x.app",
        "Foo.app/Contents/MacOS/foo",
        "/work/Foo.APP/readme.md",
        "a.md.sh",
        "a.html.desktop",
    ],
)
def test_a_name_that_is_a_script_launcher_or_installer_is_one_whatever_its_bytes_say(
    name: str,
) -> None:
    for head in (b"just text\n", b"", b"# t\n", HTML, PDF, ELF, DESKTOP):
        assert classify(name, head) is Kind.LAUNCHER


def test_only_the_last_suffix_counts() -> None:
    assert classify("x.md.exe", ELF) is Kind.LAUNCHER
    assert classify("x.sh.md", b"# a\n") is Kind.MARKDOWN
    assert classify("x.sh.txt", b"echo\n") is Kind.TEXT
    assert classify("x.app.md", b"# a\n") is Kind.MARKDOWN, "a file, not a bundle"


@pytest.mark.parametrize(
    ("name", "head"),
    [
        ("a.pdf", b"%PDX-1.7"),
        ("a.pdf", b"  %PDF-1.7"),
        ("a.pdf", PNG),
        ("a.png", PDF),
        ("a.png", b"\x89PNG"),
        ("a.jpg", b"\xff\xd8"),
        ("a.gif", b"GIF90a\x00\x00"),
        ("a.webp", b"RIFF\x00\x00\x00\x00WAVE"),
        ("a.webp", b"RIFF\x00\x00\x00\x00WEBP"[:8]),
    ],
)
def test_a_document_or_image_name_with_the_wrong_magic_is_not_that_kind(
    name: str, head: bytes
) -> None:
    kind = classify(name, head)
    assert kind in (Kind.TEXT, Kind.BINARY)
    if kind is Kind.BINARY:
        assert handoff_refusal(kind, head, 0o644) is not None
    else:
        assert mime_refusal(kind, "application/pdf") is not None


def test_a_pdf_whose_name_says_otherwise_is_not_given_a_name_by_its_bytes() -> None:
    assert classify("a.txt", PDF) is Kind.BINARY, "a name with no proposal is text or binary"
    assert classify("a", PNG) is Kind.BINARY


def test_html_must_open_a_tag_and_be_text() -> None:
    assert classify("a.html", b"plain words") is Kind.TEXT
    assert classify("a.html", b"<html>\x00<b>") is Kind.BINARY
    assert classify("a.html", b"\xff<html>") is Kind.BINARY
    assert classify("a.html", b"\n\t <html>") is Kind.HTML
    assert classify("a.html", b"\x0c<html>") is Kind.HTML
    assert classify("a.html", b"\xc2\xa0<html>") is Kind.TEXT, "a no-break space is not a space"


def test_a_nul_makes_a_named_markdown_binary_and_not_a_document() -> None:
    assert classify("a.md", b"# t\x00\n") is Kind.BINARY
    assert classify("a.txt", b"abc\x00") is Kind.BINARY


def test_text_cut_in_the_middle_of_a_character_is_still_text() -> None:
    cut = ("é" * localfiles.HEAD_SIZE).encode()[: localfiles.HEAD_SIZE - 1]
    assert len(cut) == localfiles.HEAD_SIZE - 1
    assert classify("a.txt", cut) is Kind.TEXT
    assert classify("a.txt", "é".encode()[:1]) is Kind.TEXT
    assert classify("a.txt", b"\xc3(") is Kind.BINARY, "invalid, not merely cut"


def test_the_head_is_the_first_64_kib() -> None:
    assert localfiles.HEAD_SIZE == 64 * 1024


def test_only_the_first_head_size_bytes_are_read() -> None:
    assert classify("a.txt", b"a" * localfiles.HEAD_SIZE + b"\x00") is Kind.TEXT


def test_classify_is_total_over_odd_names() -> None:
    for name in ("", ".", "..", "/", ".md", "a.", "a. md", "\x00.md", "é.MD", "a.md\n", "a//b"):
        assert isinstance(classify(name, b"x"), Kind)


def test_a_dotfile_named_md_has_no_suffix_and_so_no_proposal() -> None:
    assert classify(".md", PDF) is Kind.BINARY
    assert classify(".html", b"text") is Kind.TEXT


# ---------------------------------------------------------------------------
# handoff_refusal, mime_refusal, launch_path_refusal
# ---------------------------------------------------------------------------

ALL_HANDOFF_KINDS = [
    Kind.TEXT,
    Kind.MARKDOWN,
    Kind.HTML,
    Kind.PDF,
    Kind.PNG,
    Kind.JPEG,
    Kind.GIF,
    Kind.WEBP,
]


@pytest.mark.parametrize("kind", ALL_HANDOFF_KINDS)
def test_a_plain_file_of_an_allowed_kind_passes_the_hand_off_refusals(kind: Kind) -> None:
    assert handoff_refusal(kind, b"# plain\n", 0o644) is None


@pytest.mark.parametrize("kind", [Kind.SVG, Kind.LAUNCHER, Kind.PROGRAM, Kind.BINARY])
def test_a_kind_outside_the_allow_list_is_refused_with_what_it_looked_like(kind: Kind) -> None:
    said = str(handoff_refusal(kind, b"# plain\n", 0o644))
    assert (kind.value in said) or (kind is Kind.SVG and "SVG" in said)


@pytest.mark.parametrize("bits", [0o100, 0o010, 0o001, 0o755, 0o111, 0o4755])
@pytest.mark.parametrize("kind", ALL_HANDOFF_KINDS)
def test_a_file_with_any_execute_bit_is_refused_in_either_mode(kind: Kind, bits: int) -> None:
    assert "executable" in str(handoff_refusal(kind, b"# plain\n", bits))


@pytest.mark.parametrize("bits", [0o644, 0o600, 0o444, 0o000, 0o4000, 0o666])
def test_a_file_with_no_execute_bit_is_not_refused_for_its_mode(bits: int) -> None:
    assert handoff_refusal(Kind.TEXT, b"x", bits) is None


@pytest.mark.parametrize(
    "head",
    [
        SCRIPT,
        b"#!/usr/bin/env python\n",
        b"#!",
        b"\xef\xbb\xbf#!/bin/sh\n",
        b"\n \t#!/bin/sh\n",
    ],
)
@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN, Kind.HTML])
def test_a_script_named_as_a_document_is_refused_by_its_head(kind: Kind, head: bytes) -> None:
    assert "#!" in str(handoff_refusal(kind, head, 0o644))


@pytest.mark.parametrize(
    "head",
    [
        DESKTOP,
        b"\xef\xbb\xbf[Desktop Entry]\n",
        b"\n\n  # a comment\n#another\n\n[Desktop Entry]\nExec=x\n",
        b"  [Desktop Entry]  \r\nExec=x\r\n",
        b"[KDE Desktop Entry]\nExec=x\n",
    ],
)
@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN, Kind.HTML])
def test_a_desktop_entry_named_as_a_document_is_refused_by_its_head(
    kind: Kind, head: bytes
) -> None:
    assert "desktop entry" in str(handoff_refusal(kind, head, 0o644))


def test_a_desktop_entry_must_be_the_first_thing_to_count() -> None:
    assert handoff_refusal(Kind.TEXT, b"title\n[Desktop Entry]\n", 0o644) is None
    assert handoff_refusal(Kind.TEXT, b"see [Desktop Entry] files\n", 0o644) is None


def test_the_name_refusals_reach_the_hand_off_through_the_kind() -> None:
    for name in ("a.desktop", "a.sh", "a.command", "a.jar", "a.AppImage", "a.lnk", "a.url"):
        kind = classify(name, b"text\n")
        assert handoff_refusal(kind, b"text\n", 0o644) is not None, name
        assert isinstance(decide(placed("/work/proj/" + name), kind, context()), Refused), name


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.parametrize(
    "mime",
    [
        "text/plain",
        "text/markdown",
        "text/x-markdown",
        "text/x-python",
        "text/x-csrc",
        "text/x-c++src",
        "text/csv",
        "application/json",
        "application/yaml",
        "application/x-yaml",
        "text/yaml",
        "application/toml",
        "text/x-toml",
        "APPLICATION/JSON; charset=utf-8",
        "TEXT/PLAIN",
        "text/plain; charset=utf-8",
        " text/markdown ",
    ],
)
def test_text_may_be_typed_as_text_markdown_or_a_source_type(kind: Kind, mime: str) -> None:
    assert mime_refusal(kind, mime) is None


ALLOWED_TEXT_TYPES = sorted(
    [
        "text/x-python",
        "text/x-c",
        "text/x-csrc",
        "text/x-chdr",
        "text/x-c++",
        "text/x-c++src",
        "text/x-c++hdr",
        "text/x-java",
        "text/x-rust",
        "text/rust",
        "text/x-go",
        "text/x-lua",
        "text/x-csharp",
        "text/x-kotlin",
        "text/x-scala",
        "text/x-haskell",
        "text/x-sql",
        "text/x-diff",
        "text/x-patch",
        "text/x-log",
        "text/x-makefile",
        "text/x-cmake",
        "text/x-toml",
        "text/x-yaml",
        "text/x-ini",
        "text/x-tex",
        "text/x-rst",
        "text/x-asciidoc",
        "text/x-typescript",
        "application/javascript",
        "text/javascript",
        "application/x-javascript",
        "application/typescript",
        "text/css",
        "text/x-scss",
        "text/tab-separated-values",
    ]
)


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.parametrize("mime", ALLOWED_TEXT_TYPES)
def test_every_type_on_the_text_allow_list_is_allowed(kind: Kind, mime: str) -> None:
    assert mime_refusal(kind, mime) is None


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.parametrize(
    "mime",
    [
        "text/x-ms-regedit",
        "text/x-msdos-batch",
        "text/x-systemd-unit",
        "text/x-dbus-service",
        "text/x-foo",
        "text/x-evil-handler",
        "text/x-",
        "text/x",
        "TEXT/X-MS-REGEDIT; charset=utf-16",
        "text/html",
        "text/xml",
        "text/calendar",
        "text/vcard",
        "text/vbscript",
        "text/x-python-evil",
        "text/x-python/extra",
    ],
)
def test_a_text_x_type_that_is_not_on_the_list_is_refused(kind: Kind, mime: str) -> None:
    assert mime_refusal(kind, mime) is not None


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.parametrize("mime", ["application/x-perl", "application/x-ruby", "application/x-php"])
def test_the_types_an_interpreter_registers_for_are_refused_as_text(kind: Kind, mime: str) -> None:
    assert mime_refusal(kind, mime) is not None
    assert mime not in localfiles._TEXT_TYPES


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.parametrize("mime", ["text/x-perl", "text/x-ruby", "text/x-php"])
def test_the_text_spellings_of_perl_ruby_and_php_are_refused_as_text(kind: Kind, mime: str) -> None:
    assert mime_refusal(kind, mime) is not None
    assert mime not in localfiles._TEXT_TYPES


def test_the_msdos_batch_type_is_refused_as_one_that_can_be_run() -> None:
    assert "can be run" in str(mime_refusal(Kind.TEXT, "text/x-msdos-batch"))


def test_the_regedit_type_is_refused_as_not_a_text_type_that_is_opened() -> None:
    assert "not a text type" in str(mime_refusal(Kind.TEXT, "text/x-ms-regedit"))


def test_no_wildcard_is_left_in_the_text_types() -> None:
    assert all("*" not in t for t in localfiles._TEXT_TYPES)
    assert "text/x-" not in localfiles._TEXT_TYPES


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.parametrize(
    "mime",
    [
        "text/x-shellscript",
        "application/x-shellscript",
        "application/x-sh",
        "application/x-desktop",
        "text/x-desktop",
        "application/x-executable",
        "application/x-pie-executable",
        "application/x-sharedlib",
        "application/x-ms-dos-executable",
        "application/x-mach-o-executable",
        "application/x-foo-executable",
        "application/x-java-archive",
        "application/vnd.appimage",
        "text/x-shellscript; charset=us-ascii",
        "APPLICATION/X-EXECUTABLE",
    ],
)
def test_text_typed_as_a_script_a_desktop_entry_or_a_program_is_refused(
    kind: Kind, mime: str
) -> None:
    # `xdg-mime` types a `.md` that is a shell script `text/markdown` and a symlink to
    # a program `application/x-executable`; the refusal is on the type it says for the
    # exact path to be launched.
    assert "can be run" in str(mime_refusal(kind, mime))


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.parametrize(
    "mime",
    [
        "",
        "  ",
        ";",
        "text/",
        "text/x-",
        "text/html",
        "application/xml",
        "text/xml",
        "application/xhtml+xml",
        "image/svg+xml",
        "application/x-xml",
        "application/ld+json",
        "image/png",
        "x",
    ],
)
def test_text_with_an_unknown_or_missing_type_is_refused(kind: Kind, mime: str) -> None:
    assert mime_refusal(kind, mime) is not None


@pytest.mark.parametrize(
    ("kind", "own"),
    [
        (Kind.HTML, "text/html"),
        (Kind.PDF, "application/pdf"),
        (Kind.PNG, "image/png"),
        (Kind.JPEG, "image/jpeg"),
        (Kind.GIF, "image/gif"),
        (Kind.WEBP, "image/webp"),
    ],
)
def test_html_pdf_and_images_allow_only_their_own_type(kind: Kind, own: str) -> None:
    assert mime_refusal(kind, own) is None
    assert mime_refusal(kind, own.upper() + "; charset=utf-8") is None
    for other in (
        "text/plain",
        "application/x-executable",
        "text/x-shellscript",
        "application/octet-stream",
        "application/x-desktop",
        "",
        *({"text/html", "image/png", "application/pdf"} - {own}),
    ):
        assert mime_refusal(kind, other) is not None, other


def test_html_allows_text_html_and_xhtml_and_says_both_when_it_refuses() -> None:
    assert mime_refusal(Kind.HTML, "application/xhtml+xml") is None
    assert mime_refusal(Kind.HTML, "Application/XHTML+xml; charset=utf-8") is None
    why = str(mime_refusal(Kind.HTML, "application/xml"))
    assert "text/html" in why and "application/xhtml+xml" in why
    assert mime_refusal(Kind.HTML, "image/svg+xml") is not None


def test_an_xhtml_name_is_a_page_and_its_copy_is_named_html() -> None:
    head = b"<?xml version='1.0'?><html xmlns='http://www.w3.org/1999/xhtml'/>"
    assert classify("a.xhtml", head) is Kind.HTML
    name = copy_name(Kind.HTML, head)
    assert name is not None and name.endswith(".html")


def test_a_type_that_could_not_be_read_says_so() -> None:
    assert "could not be read" in str(mime_refusal(Kind.TEXT, ""))
    assert "could not be read" in str(mime_refusal(Kind.PDF, " ; charset=x"))


@pytest.mark.parametrize("kind", [Kind.SVG, Kind.LAUNCHER, Kind.PROGRAM, Kind.BINARY])
def test_no_type_makes_a_kind_outside_the_allow_list_openable(kind: Kind) -> None:
    for mime in ("text/plain", "image/svg+xml", "application/x-executable"):
        assert mime_refusal(kind, mime) is not None


@pytest.mark.parametrize(
    "resolved",
    [
        "/work/proj/a.md",
        "/work/proj/with space/a b.md",
        "/work/proj/-leading-dash-inside.md",
        "/work/proj/é.md",
        "/",
    ],
)
def test_an_absolute_resolved_path_without_refused_characters_may_be_launched(
    resolved: str,
) -> None:
    assert launch_path_refusal(resolved) is None


@pytest.mark.parametrize(
    ("resolved", "why"),
    [
        ("", "not absolute"),
        ("a.md", "not absolute"),
        ("./a.md", "not absolute"),
        ("-rf", "not absolute"),
        ("file:///work/a.md", "not absolute"),
        ("/work/proj/a\nb.md", "U+000A"),
        ("/work/proj/a‮b.md", "U+202E"),
        ("/work/proj/a b.md", "U+00A0"),
        ("/work/proj/a\tb.md", "U+0009"),
        ("/work/proj/a\x00b.md", "U+0000"),
        ("/work/proj/a\ud800b.md", "U+D800"),
        ("/work/proj/a b.md", "U+2028"),
        ("/work/proj/" + "a/" * links.MAX_LENGTH, "longer than"),
    ],
)
def test_a_resolved_path_that_could_be_read_as_other_than_one_argument_is_refused(
    resolved: str, why: str
) -> None:
    assert why in str(launch_path_refusal(resolved))


def test_a_symlink_target_that_holds_a_newline_is_refused_though_the_written_link_was_clean() -> (
    None
):
    tree = Tree({"/work/proj/clean.md": "/work/proj/dir\n/evil.md"})
    written = parse("clean.md")
    assert isinstance(written, LocalRef)
    result = place(written, context(tree), tree, HOME)
    assert isinstance(result, Placed)
    assert "U+000A" in refusal(decide(result, Kind.MARKDOWN, context(tree)))


def test_a_resolved_path_that_could_start_an_option_cannot_be_the_original() -> None:
    # A root of `-` is not absolute, but a resolved name inside a root can begin with it.
    action = decide(placed("/work/proj/-x"), Kind.TEXT, context())
    assert isinstance(action, Handoff) and action.resolved == "/work/proj/-x"


# ---------------------------------------------------------------------------
# decide, and the policy matrix
# ---------------------------------------------------------------------------

ATTENDED = context()
UNATTENDED = context(unattended=True)
WATCHED_PATH = "/work/proj/a.md"
REGION = "/work/auto"
IN_REGION = context(unattended_regions=(REGION,), roots=("/work/proj", REGION))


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


def shown(path: str = WATCHED_PATH) -> Placed:
    return Placed(LocalRef(path, 12, 20, 3), path, "/work/proj")


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
def test_text_from_an_attended_session_is_handed_over_as_the_original(kind: Kind) -> None:
    assert decide(shown(), kind, ATTENDED) == Handoff(
        kind, Mode.ORIGINAL, WATCHED_PATH, scripts_blocked=False, unattended=False
    )


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
def test_text_from_an_unattended_session_is_handed_over_as_the_original(kind: Kind) -> None:
    assert decide(shown(), kind, UNATTENDED) == Handoff(
        kind, Mode.ORIGINAL, WATCHED_PATH, scripts_blocked=False, unattended=True
    )


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.usefixtures("narrower_treatment")
def test_text_from_an_unattended_session_is_handed_over_as_a_copy_when_narrower(kind: Kind) -> None:
    assert decide(shown(), kind, UNATTENDED) == Handoff(
        kind, Mode.COPY, WATCHED_PATH, scripts_blocked=False, unattended=True
    )


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
def test_text_in_a_directory_an_autonomous_session_writes_is_the_original(kind: Kind) -> None:
    for who in (IN_REGION, context(unattended=True, unattended_regions=(REGION,))):
        result = decide(shown(f"{REGION}/notes/a.md"), kind, who)
        assert isinstance(result, Handoff) and result.mode is Mode.ORIGINAL


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
@pytest.mark.usefixtures("narrower_treatment")
def test_text_in_a_directory_an_autonomous_session_writes_is_a_copy_when_narrower(
    kind: Kind,
) -> None:
    in_region = shown(f"{REGION}/notes/a.md")
    outside = shown("/work/auto-not/a.md")
    result = decide(in_region, kind, IN_REGION)
    assert isinstance(result, Handoff) and result.mode is Mode.COPY and not result.unattended
    assert result.in_region
    result = decide(outside, kind, IN_REGION)
    assert isinstance(result, Handoff) and result.mode is Mode.ORIGINAL, "components, not text"
    assert decide(shown(), kind, IN_REGION) == decide(shown(), kind, ATTENDED)


def test_the_copy_for_text_from_an_unattended_writer_is_its_own_parameter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(localfiles, "TEXT_COPY_WHEN_UNATTENDED", True)
    result = decide(shown(), Kind.MARKDOWN, UNATTENDED)
    assert isinstance(result, Handoff) and result.mode is Mode.COPY
    result = decide(shown(f"{REGION}/a.md"), Kind.MARKDOWN, IN_REGION)
    assert (
        isinstance(result, Handoff) and result.mode is Mode.ORIGINAL
    ), "the place is not the writer"


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN, Kind.HTML])
def test_the_region_copy_is_its_own_parameter_and_is_off(
    kind: Kind, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert localfiles.REGION_COPY is False
    in_region = shown(f"{REGION}/a.md")
    outside = shown("/work/auto-not/a.md")
    for who in (IN_REGION, context(unattended=True, unattended_regions=(REGION,))):
        result = decide(in_region, kind, who)
        assert isinstance(result, Handoff) and result.mode is Mode.ORIGINAL
        assert result.in_region
    monkeypatch.setattr(localfiles, "REGION_COPY", True)
    for who in (IN_REGION, context(unattended=True, unattended_regions=(REGION,))):
        result = decide(in_region, kind, who)
        assert isinstance(result, Handoff) and result.mode is Mode.COPY, "either writer"
        assert result.in_region and result.scripts_blocked is (kind is Kind.HTML)
    result = decide(outside, kind, IN_REGION)
    assert isinstance(result, Handoff) and result.mode is Mode.ORIGINAL and not result.in_region
    assert decide(shown(), kind, IN_REGION) == decide(shown(), kind, ATTENDED)


def test_the_writer_constants_leave_a_file_in_a_region_alone_for_an_attended_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(localfiles, "HTML_COPY_WHEN_UNATTENDED", True)
    monkeypatch.setattr(localfiles, "TEXT_COPY_WHEN_UNATTENDED", True)
    for kind, path in ((Kind.HTML, f"{REGION}/a.html"), (Kind.TEXT, f"{REGION}/a.txt")):
        result = decide(shown(path), kind, IN_REGION)
        assert isinstance(result, Handoff) and result.mode is Mode.ORIGINAL


def _rank(action: Action) -> int:
    if isinstance(action, Refused):
        return 0
    return 1 if action.mode is Mode.COPY else 2


@pytest.mark.parametrize("html_unattended", list(localfiles.HtmlRoute))
@pytest.mark.parametrize("html_attended", list(localfiles.HtmlRoute))
@pytest.mark.parametrize("flags", range(8))
def test_no_setting_makes_an_unattended_context_more_permissive_than_an_attended_one(
    monkeypatch: pytest.MonkeyPatch,
    html_attended: localfiles.HtmlRoute,
    html_unattended: localfiles.HtmlRoute,
    flags: int,
) -> None:
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", html_attended)
    monkeypatch.setattr(localfiles, "HTML_UNATTENDED", html_unattended)
    monkeypatch.setattr(localfiles, "HTML_COPY_WHEN_UNATTENDED", bool(flags & 1))
    monkeypatch.setattr(localfiles, "TEXT_COPY_WHEN_UNATTENDED", bool(flags & 2))
    monkeypatch.setattr(localfiles, "REGION_COPY", bool(flags & 4))
    for kind, name in ((Kind.HTML, "a.html"), (Kind.TEXT, "a.txt")):
        for path in (f"{REGION}/{name}", f"/work/proj/{name}"):
            attended = decide(shown(path), kind, context(unattended_regions=(REGION,)))
            unattended = decide(
                shown(path), kind, context(unattended=True, unattended_regions=(REGION,))
            )
            assert _rank(unattended) <= _rank(attended), (kind, path)


def test_an_unattended_page_takes_the_less_permissive_of_the_two_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.SCRIPTS_BLOCKED_COPY)
    assert decide(shown(), Kind.HTML, UNATTENDED) == Handoff(
        Kind.HTML, Mode.COPY, WATCHED_PATH, scripts_blocked=True, unattended=True
    )
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.REFUSED)
    assert "browser" in refusal(decide(shown(), Kind.HTML, UNATTENDED))
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.ORIGINAL_WITH_SCRIPTS)
    monkeypatch.setattr(localfiles, "HTML_UNATTENDED", localfiles.HtmlRoute.SCRIPTS_BLOCKED_COPY)
    assert decide(shown(), Kind.HTML, UNATTENDED) == Handoff(
        Kind.HTML, Mode.COPY, WATCHED_PATH, scripts_blocked=True, unattended=True
    )
    assert decide(shown(), Kind.HTML, ATTENDED) == Handoff(
        Kind.HTML, Mode.ORIGINAL, WATCHED_PATH, scripts_blocked=False, unattended=False
    )


def test_in_unattended_region_is_component_wise_and_needs_a_resolved_context() -> None:
    inside = context(unattended_regions=(REGION,))
    assert localfiles.in_unattended_region(f"{REGION}/a", inside)
    assert localfiles.in_unattended_region(REGION, inside)
    assert not localfiles.in_unattended_region(f"{REGION}-2/a", inside)
    assert not localfiles.in_unattended_region("/work/proj/a", inside)
    assert not localfiles.in_unattended_region(REGION, ATTENDED)


def test_a_region_that_is_a_symlink_is_resolved_with_the_context() -> None:
    tree = Tree({"/work/current": REGION})
    inside = context(tree, unattended_regions=("/work/current",))
    assert inside.unattended_regions == (REGION,)
    assert localfiles.in_unattended_region(f"{REGION}/a.md", inside)


@pytest.mark.parametrize("who", [ATTENDED, UNATTENDED], ids=["attended", "unattended"])
def test_svg_is_refused_by_both_because_it_can_carry_script_and_nothing_shows_source(
    who: LinkContext,
) -> None:
    assert "SVG" in refusal(decide(shown(), Kind.SVG, who))


def test_html_for_an_attended_session_is_the_original_with_its_scripts_running() -> None:
    assert decide(shown(), Kind.HTML, ATTENDED) == Handoff(
        Kind.HTML, Mode.ORIGINAL, WATCHED_PATH, scripts_blocked=False, unattended=False
    )


def test_an_html_original_is_held_to_the_path_rule_an_original_text_is() -> None:
    assert "U+000A" in refusal(decide(shown("/work/proj/a\nb.html"), Kind.HTML, ATTENDED))


def test_html_in_a_directory_an_autonomous_session_writes_is_the_original() -> None:
    in_region = shown(f"{REGION}/notes/a.html")
    assert decide(in_region, Kind.HTML, IN_REGION) == Handoff(
        Kind.HTML,
        Mode.ORIGINAL,
        in_region.resolved,
        scripts_blocked=False,
        unattended=False,
        in_region=True,
    )
    assert decide(shown(), Kind.HTML, IN_REGION) == decide(shown(), Kind.HTML, ATTENDED)


@pytest.mark.usefixtures("narrower_treatment")
def test_html_in_an_autonomous_sessions_directory_is_the_blocked_copy_when_narrower() -> None:
    in_region = shown(f"{REGION}/notes/a.html")
    outside = shown("/work/auto-not/a.html")
    assert decide(in_region, Kind.HTML, IN_REGION) == Handoff(
        Kind.HTML,
        Mode.COPY,
        in_region.resolved,
        scripts_blocked=True,
        unattended=False,
        in_region=True,
    )
    result = decide(outside, Kind.HTML, IN_REGION)
    assert isinstance(result, Handoff) and result.mode is Mode.ORIGINAL, "components, not text"
    assert decide(shown(), Kind.HTML, IN_REGION) == decide(shown(), Kind.HTML, ATTENDED)


def test_the_copy_for_html_from_an_unattended_writer_is_its_own_parameter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(localfiles, "HTML_COPY_WHEN_UNATTENDED", True)
    result = decide(shown(f"{REGION}/a.html"), Kind.HTML, IN_REGION)
    assert (
        isinstance(result, Handoff) and result.mode is Mode.ORIGINAL
    ), "the place is not the writer"
    assert decide(shown(), Kind.HTML, UNATTENDED) == Handoff(
        Kind.HTML, Mode.COPY, WATCHED_PATH, scripts_blocked=True, unattended=True
    )


def test_html_for_an_unattended_session_is_the_original_with_its_scripts_running() -> None:
    assert decide(shown(), Kind.HTML, UNATTENDED) == Handoff(
        Kind.HTML, Mode.ORIGINAL, WATCHED_PATH, scripts_blocked=False, unattended=True
    )


def test_html_for_an_unattended_session_is_one_route_and_can_be_refused_or_copied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(localfiles, "HTML_UNATTENDED", localfiles.HtmlRoute.REFUSED)
    assert "browser" in refusal(decide(shown(), Kind.HTML, UNATTENDED))
    assert isinstance(decide(shown(), Kind.HTML, ATTENDED), Handoff), "attended is its own route"
    monkeypatch.setattr(localfiles, "HTML_UNATTENDED", localfiles.HtmlRoute.SCRIPTS_BLOCKED_COPY)
    assert decide(shown(), Kind.HTML, UNATTENDED) == Handoff(
        Kind.HTML, Mode.COPY, WATCHED_PATH, scripts_blocked=True, unattended=True
    )


def test_html_with_the_copy_route_is_a_copy_with_scripts_blocked_in_a_watched_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.SCRIPTS_BLOCKED_COPY)
    assert decide(shown(), Kind.HTML, ATTENDED) == Handoff(
        Kind.HTML, Mode.COPY, WATCHED_PATH, scripts_blocked=True, unattended=False
    )
    monkeypatch.setattr(localfiles, "REGION_COPY", True)
    assert decide(shown(f"{REGION}/a.html"), Kind.HTML, IN_REGION) == Handoff(
        Kind.HTML,
        Mode.COPY,
        f"{REGION}/a.html",
        scripts_blocked=True,
        unattended=False,
        in_region=True,
    )
    assert with_csp(b"<p>").startswith(BOM + META)


@pytest.mark.parametrize("who", [ATTENDED, UNATTENDED], ids=["attended", "unattended"])
@pytest.mark.parametrize("kind", [Kind.PDF, Kind.PNG, Kind.JPEG, Kind.GIF, Kind.WEBP])
def test_images_and_pdfs_are_handed_over_as_a_copy_by_both(kind: Kind, who: LinkContext) -> None:
    assert decide(shown(), kind, who) == Handoff(
        kind, Mode.COPY, WATCHED_PATH, scripts_blocked=False, unattended=who.unattended
    )


@pytest.mark.parametrize("who", [ATTENDED, UNATTENDED], ids=["attended", "unattended"])
@pytest.mark.parametrize("kind", [Kind.PROGRAM, Kind.BINARY, Kind.LAUNCHER])
def test_a_program_a_launcher_or_binary_is_refused_with_what_it_looked_like(
    kind: Kind, who: LinkContext
) -> None:
    assert kind.value in refusal(decide(shown(), kind, who))


def test_every_kind_has_an_action_and_only_the_listed_ones_are_ever_handed_over() -> None:
    handed = set()
    for kind in Kind:
        for who in (ATTENDED, UNATTENDED, IN_REGION):
            action = decide(shown(), kind, who)
            assert isinstance(action, (Handoff, Refused))
            if isinstance(action, Handoff):
                handed.add(kind)
    assert handed == set(ALL_HANDOFF_KINDS)


def test_only_an_original_carries_a_path_that_will_be_an_argument_and_decide_checked_it() -> None:
    for kind in Kind:
        action = decide(shown("/work/proj/-rf\n"), kind, ATTENDED)
        if isinstance(action, Handoff):
            assert action.mode is Mode.COPY, "a refused character in the original is a refusal"
            fields = {f.name for f in dataclasses.fields(action)}
            assert "path" not in fields and "argv" not in fields and "ref" not in fields
    original = decide(shown("/work/proj/ok b.md"), Kind.MARKDOWN, ATTENDED)
    assert isinstance(original, Handoff) and original.mode is Mode.ORIGINAL
    assert launch_path_refusal(original.resolved) is None


def test_the_defaults_that_hang_on_the_operators_choices_are_the_decided_ones() -> None:
    assert localfiles.HTML_ATTENDED is localfiles.HtmlRoute.ORIGINAL_WITH_SCRIPTS
    assert localfiles.HTML_UNATTENDED is localfiles.HtmlRoute.ORIGINAL_WITH_SCRIPTS
    assert localfiles.HTML_COPY_WHEN_UNATTENDED is False
    assert localfiles.TEXT_COPY_WHEN_UNATTENDED is False
    assert localfiles.UNATTENDED_ROOTS_NARROWER is False


def test_html_route_for_an_attended_session_can_be_changed_in_one_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(localfiles, "HTML_ATTENDED", localfiles.HtmlRoute.REFUSED)
    assert isinstance(decide(shown(), Kind.HTML, ATTENDED), Refused)


def test_a_hand_off_has_no_way_to_say_it_need_not_ask() -> None:
    assert "confirm" not in {f.name for f in dataclasses.fields(Handoff)}


# ---------------------------------------------------------------------------
# The copy
# ---------------------------------------------------------------------------

COPY_NAME = re.compile(r"[0-9a-f]{16}\.(txt|md|html|pdf|png|jpg|gif|webp)")


@pytest.mark.parametrize("kind", ALL_HANDOFF_KINDS)
def test_the_copys_name_is_hex_and_our_extension_and_nothing_the_model_wrote(
    kind: Kind,
) -> None:
    name = copy_name(kind, b"content")
    assert name is not None and COPY_NAME.fullmatch(name)


def test_the_copys_extensions_are_the_tables_and_the_hash_is_the_contents() -> None:
    import hashlib

    digest = hashlib.sha256(b"content").hexdigest()[:16]
    assert {k: copy_name(k, b"content") for k in ALL_HANDOFF_KINDS} == {
        Kind.TEXT: f"{digest}.txt",
        Kind.MARKDOWN: f"{digest}.md",
        Kind.HTML: f"{digest}.html",
        Kind.PDF: f"{digest}.pdf",
        Kind.PNG: f"{digest}.png",
        Kind.JPEG: f"{digest}.jpg",
        Kind.GIF: f"{digest}.gif",
        Kind.WEBP: f"{digest}.webp",
    }


def test_the_copys_name_follows_the_bytes_and_so_ignores_the_path_it_came_from() -> None:
    assert copy_name(Kind.PDF, b"a") == copy_name(Kind.PDF, b"a")
    assert copy_name(Kind.PDF, b"a") != copy_name(Kind.PDF, b"b")
    assert copy_name(Kind.PDF, b"a") != copy_name(Kind.PNG, b"a")
    assert list(inspect.signature(copy_name).parameters) == ["kind", "content"]


@pytest.mark.parametrize("kind", [Kind.SVG, Kind.LAUNCHER, Kind.PROGRAM, Kind.BINARY])
def test_a_kind_that_is_never_handed_over_has_no_copy_name(kind: Kind) -> None:
    assert copy_name(kind, b"x") is None


# ---------------------------------------------------------------------------
# with_csp
# ---------------------------------------------------------------------------

META = localfiles._POLICY_META
BOM = b"\xef\xbb\xbf"


def test_the_policy_blocks_script_network_forms_and_base() -> None:
    text = META.decode()
    assert "default-src 'none'" in text
    assert "style-src 'unsafe-inline'" in text
    assert "img-src data:" in text
    assert "form-action 'none'" in text
    assert "base-uri 'none'" in text
    assert "script-src" not in text and "unsafe-eval" not in text
    assert 'http-equiv="Content-Security-Policy"' in text


def test_a_page_with_no_doctype_gets_the_policy_before_everything() -> None:
    page = b"<script>alert(1)</script><p>x"
    assert with_csp(page) == BOM + META + page


def test_a_page_with_a_doctype_gets_the_policy_as_the_first_thing_after_it() -> None:
    page = b"<!DOCTYPE html>\n<html><head><script>x</script></head>"
    assert (
        with_csp(page)
        == BOM + b"<!DOCTYPE html>" + META + b"\n<html><head><script>x</script></head>"
    )


def test_a_byte_order_mark_stays_first_and_a_doctype_after_it_is_found() -> None:
    page = b"\xef\xbb\xbf<!doctype html><p>"
    assert with_csp(page) == BOM + b"<!doctype html>" + META + b"<p>"
    assert with_csp(BOM + b"<p>") == BOM + META + b"<p>"


def test_white_space_before_the_doctype_is_kept_and_the_policy_follows_the_doctype() -> None:
    assert with_csp(b"\n  <!doctype html><p>") == BOM + b"\n  <!doctype html>" + META + b"<p>"


@pytest.mark.parametrize(
    "page",
    [
        b"<script>alert(1)</script><html><head><title>t</title></head>",
        b"<!-- note --><script>alert(1)</script><html><head></head>",
        b"<!-- note --><html><head></head><script>alert(1)</script>",
        b"<!doctype html><!-- note --><script>alert(1)</script><html><head></head>",
        b"\xef\xbb\xbf<!DOCTYPE html>\n<script>alert(1)</script><html><head></head>",
        b"\xef\xbb\xbf<script>alert(1)</script><!-- c --><html>",
    ],
)
def test_the_policy_comes_before_a_script_or_a_comment_ahead_of_the_html_element(
    page: bytes,
) -> None:
    out = with_csp(page)
    at = out.index(META)
    assert out.count(META) == 1
    assert b"<script" not in out[:at], "a script ahead of the policy runs before it"
    assert b"<!--" not in out[:at], "nothing but a BOM and a doctype may precede the policy"
    assert b"<html" not in out[:at] and b"<head" not in out[:at]
    assert out[:at].removeprefix(BOM).lower().strip() in (b"", b"<!doctype html>")


def test_a_page_with_a_head_is_not_searched_for_one_and_still_gets_the_policy_first() -> None:
    page = b"<html><head><title>t</title></head><body>"
    assert with_csp(page) == BOM + META + page


def test_a_page_with_its_own_policy_keeps_it_after_ours() -> None:
    own = b'<meta http-equiv="Content-Security-Policy" content="script-src *">'
    page = b"<!doctype html>" + own + b"<p>"
    out = with_csp(page)
    assert out == BOM + b"<!doctype html>" + META + own + b"<p>"
    assert out.index(META) < out.index(own)


def test_a_script_before_a_doctype_is_not_stepped_over() -> None:
    page = b"<script>alert(1)</script><!doctype html><p>"
    out = with_csp(page)
    assert out.startswith(BOM + META), "a script ahead of the policy would run before it"


def test_a_comment_that_hides_a_doctype_or_a_script_is_not_trusted() -> None:
    # `<!-->` is a whole comment to a browser, so a reader that looked for the end of the
    # comment would take the script that follows for part of it.
    page = b"<!--><script>alert(1)</script>--><!doctype html><p>"
    assert with_csp(page).startswith(BOM + META)
    page = b"<!-- <!doctype html> --><script>alert(1)</script>"
    assert with_csp(page).startswith(BOM + META)


def test_a_doctype_named_inside_a_script_is_not_a_doctype() -> None:
    page = b"<script>'<!doctype html>'</script>"
    assert with_csp(page).startswith(BOM + META)


def test_a_doctype_is_ended_by_the_first_bracket_as_a_browser_ends_it() -> None:
    page = b'<!doctype html public "a>b"><script>x</script>'
    out = with_csp(page)
    assert out.startswith(BOM + b'<!doctype html public "a>') and out.index(META) == len(
        BOM + b'<!doctype html public "a>'
    )


def test_an_empty_or_odd_page_still_gets_the_policy() -> None:
    assert with_csp(b"") == BOM + META
    assert with_csp(b"<!doctype") == BOM + META + b"<!doctype"
    assert with_csp(BOM) == BOM + META


def test_the_policy_is_added_once_to_what_it_is_given_and_changes_nothing_else() -> None:
    page = b"<!doctype html><title>\xc3\xa9</title>"
    out = with_csp(page)
    assert out.count(META) == 1
    assert out.replace(META, b"") == BOM + page


@pytest.mark.parametrize("page", [b"<p>x", BOM + b"<p>x", b"<!doctype html><p>", b"", BOM])
def test_the_copy_always_begins_with_one_byte_order_mark(page: bytes) -> None:
    # A byte order mark beats any `<meta charset>`, so the page cannot choose a decoding
    # under which the policy is not read as the element it is.
    out = with_csp(page)
    assert out.startswith(BOM)
    assert not out.startswith(BOM + BOM)


def test_an_iso_2022_jp_doctype_cannot_swallow_the_policy() -> None:
    page = b'<!DOCTYPE html\x1b$B>\x1b(B><meta charset="iso-2022-jp"><script>alert(1)</script>'
    assert "escape" in str(handoff_refusal(Kind.HTML, page, 0o644))
    out = with_csp(page)
    assert out.startswith(BOM + META), "a doctype that spans a control byte is not stepped over"


def test_a_doctype_does_not_span_a_control_byte() -> None:
    assert with_csp(b"<!doctype html\x01>x").startswith(BOM + META)
    assert with_csp(b"<!doctype\thtml\n>x") == BOM + b"<!doctype\thtml\n>" + META + b"x"


@pytest.mark.parametrize(
    "page",
    [
        b"<!doctype html>\x1b",
        b"<p>\x1b$B",
        b"<meta charset=iso-2022-jp>\x1b(B",
    ],
)
def test_html_holding_an_escape_byte_is_refused(page: bytes) -> None:
    assert "escape" in str(handoff_refusal(Kind.HTML, page, 0o644))
    assert "escape" in str(localfiles.page_refusal(page))


def test_an_escape_byte_in_other_kinds_is_not_this_refusals_business() -> None:
    assert handoff_refusal(Kind.TEXT, b"\x1b[0mcolour", 0o644) is None
    assert handoff_refusal(Kind.MARKDOWN, b"\x1b[0mcolour", 0o644) is None


REFRESHES = [
    b'<meta http-equiv="refresh" content="0;url=file:///x.html">',
    b"<meta http-equiv='refresh' content='0'>",
    b"<meta http-equiv=refresh content=0>",
    b'<META HTTP-EQUIV="REFRESH" CONTENT="0">',
    b'<meta http-equiv = "Refresh" content="5">',
    b'<meta http-equiv\t=\n"refresh" content="5">',
    b'<meta http-equiv=" refresh" content="5">',
    b"<meta http-equiv=' \nrefresh'>",
    b'<meta content="0" http-equiv="refresh">',
    b'<!-- <meta http-equiv="refresh" content="0"> -->',
    b'<!-- x --><p>a</p><meta http-equiv="refresh" content="0">',
    b'<meta http-equiv="refresh',
    b'<meta http-equiv="&#114;efresh" content="0">',
    b'<meta http-equiv="re&#x66;resh" content="0">',
    b"<meta http-equiv=&#114;efresh content=0>",
]


@pytest.mark.parametrize("page", REFRESHES)
def test_html_that_redirects_itself_is_refused_at_every_stage_that_asks(page: bytes) -> None:
    said = str(handoff_refusal(Kind.HTML, page, 0o644))
    assert "redirects itself" in said
    assert "redirects itself" in str(localfiles.page_refusal(page))
    assert "redirects itself" in str(handoff_refusal(Kind.HTML, BOM + page, 0o644))


@pytest.mark.parametrize(
    "page",
    [
        b'<meta http-equiv="Content-Security-Policy" content="x">',
        b'<meta http-equiv="content-type" content="text/html">',
        b'<meta name="refresh" content="0">',
        b"<p>a refresh of the page, http-equiv is an attribute</p>",
        b"<p>x</p>",
        b"",
    ],
)
def test_html_that_does_not_redirect_itself_is_not_refused_for_it(page: bytes) -> None:
    assert handoff_refusal(Kind.HTML, page, 0o644) is None
    assert localfiles.page_refusal(page) is None


@pytest.mark.parametrize("page", [*REFRESHES, b"<p>\x1b$B"])
def test_the_page_refusals_are_the_copy_routes_and_an_original_is_not_held_to_them(
    page: bytes,
) -> None:
    assert handoff_refusal(Kind.HTML, page, 0o644) is not None, "stricter unless told"
    assert handoff_refusal(Kind.HTML, page, 0o644, page_policy=False) is None


def test_the_other_refusals_hold_an_html_original_whatever_the_page_policy() -> None:
    off = {"page_policy": False}
    assert "executable" in str(handoff_refusal(Kind.HTML, b"<p>", 0o755, **off))
    assert "#!" in str(handoff_refusal(Kind.HTML, b"#!/bin/sh\n<p>", 0o644, **off))
    assert "desktop entry" in str(handoff_refusal(Kind.HTML, b"[Desktop Entry]\n", 0o644, **off))
    assert "SVG" in str(handoff_refusal(Kind.SVG, b"<svg/>", 0o644, **off))


@pytest.mark.parametrize("kind", [Kind.TEXT, Kind.MARKDOWN])
def test_a_refresh_in_text_or_markdown_is_only_text(kind: Kind) -> None:
    assert handoff_refusal(kind, b'<meta http-equiv="refresh" content="0">', 0o644) is None


# ---------------------------------------------------------------------------
# Bare tokens
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("pptmstr/links.py", LocalRef("pptmstr/links.py")),
        ("pptmstr/links.py:103", LocalRef("pptmstr/links.py", 103)),
        ("a.py:12:3", LocalRef("a.py", 12, None, 3)),
        ("README.md", LocalRef("README.md")),
        ("and/or", LocalRef("and/or")),
        ("km/h", LocalRef("km/h")),
        ("v1.2", LocalRef("v1.2")),
        ("~/notes/x.md", LocalRef("~/notes/x.md")),
        ("/etc/hosts", LocalRef("/etc/hosts")),
        ("../x.md", LocalRef("../x.md")),
        ("@types/node/index.d.ts", LocalRef("@types/node/index.d.ts")),
        ("_private.py", LocalRef("_private.py")),
        ("naïve/café.md", LocalRef("naïve/café.md")),
        (".env", LocalRef(".env")),
    ],
)
def test_a_token_shaped_like_a_path_is_proposed(token: str, expected: LocalRef) -> None:
    assert bare_ref(token) == expected


@pytest.mark.parametrize(
    "token",
    [
        "",
        "a/" * 600 + "b.md",
        "word",
        "e",
        "I/O/",
        "3.14",
        "0.3.0",
        "12/23",
        "1/2",
        "https://example.com/a.md",
        "file:///etc/passwd",
        "a.py:12:3:4",
        "a.py#L12",
        "a%20b.md",
        "a b.md",
        "a?b.md",
        "a*.md",
        "a\\b.md",
        "~root/x.md",
        "a~b.md",
        "-rf/x.md",
        "$HOME/x.md",
        "//host/x.md",
        "/",
        "./",
        "..",
        ".",
        "a/..",
        "a/b/",
        "a" * 2000 + ".md",
        "a\u202eb.md",
        "a.verylongextension",
        "C:\\x.md",
        "x:y/z.md",
    ],
)
def test_a_token_that_is_not_shaped_like_a_path_is_not_proposed(token: str) -> None:
    assert bare_ref(token) is None


def test_a_token_is_found_in_prose_with_its_punctuation_taken_off() -> None:
    text = "See pptmstr/links.py:103, (tests/test_links.py), and `x`. Then a/b.md; `[c/d.md]`."
    found = [(text[b.start : b.end], b.ref) for b in bare_candidates(text)]
    assert found == [
        ("pptmstr/links.py:103", LocalRef("pptmstr/links.py", 103)),
        ("tests/test_links.py", LocalRef("tests/test_links.py")),
        ("a/b.md", LocalRef("a/b.md")),
        ("c/d.md", LocalRef("c/d.md")),
    ]


def test_the_span_of_a_candidate_is_exactly_the_text_that_would_be_linked() -> None:
    text = "x  **docs/a.md**.\n(see ~/n/b.md)"
    for bare in bare_candidates(text):
        assert text[bare.start : bare.end] in ("docs/a.md", "~/n/b.md")


def test_a_bracket_around_a_token_is_not_part_of_it() -> None:
    assert [b.ref.path for b in bare_candidates("(x/y.md)")] == ["x/y.md"]
    assert [b.ref.path for b in bare_candidates("[x/y.md]")] == ["x/y.md"]


def test_an_address_in_prose_is_not_a_candidate_and_is_left_to_the_address_rule() -> None:
    assert bare_candidates("see https://example.com/a/b.html and mailto:a@b.example") == ()


def test_cjk_punctuation_ends_a_token_as_it_ends_an_address() -> None:
    found = bare_candidates("a/b.md。c/d.md，e/f.md")
    assert [b.ref.path for b in found] == ["a/b.md", "c/d.md", "e/f.md"]


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        (")" * 100_000, 0),
        ("a/b.md" + ")" * 100_000, 6),
        ("(" + "]" * 100_000, 1),
        ("}" * 100_000, 0),
        ("." * 100_000, 0),
    ],
)
def test_a_long_run_of_closers_is_trimmed_in_linear_time(text: str, kept: int) -> None:
    # Counting the brackets inside the loop made this about n squared: seconds.
    started = time.perf_counter()
    assert localfiles._trimmed(text, 0, len(text)) == kept
    assert bare_candidates(text) == ()
    assert time.perf_counter() - started < 0.5


def test_trimming_is_unchanged_for_the_ordinary_cases() -> None:
    assert localfiles._trimmed("(a/b.md)", 1, 8) == 7
    assert localfiles._trimmed("a/b(1).md)", 0, 10) == 9
    assert localfiles._trimmed("f(x/y.md)", 0, 9) == 9
    assert localfiles._trimmed("x/y.md).,", 0, 9) == 6
    assert localfiles._trimmed("[a]b]", 0, 5) == 4
    assert localfiles._trimmed("{a}}}", 0, 5) == 3
    assert localfiles._trimmed("a/b.md;", 0, 7) == 6


def test_a_run_longer_than_the_bound_is_not_a_candidate() -> None:
    too_long = "a/" + "b" * localfiles.BARE_MAX + ".md"
    assert bare_candidates(too_long) == ()
    assert bare_candidates("x/" + "b" * 100 + ".md")


def test_bare_candidates_is_total_over_whatever_text_it_is_given() -> None:
    for text in ("", " ", "\x00", "\ud800", "a" * 10_000, "/" * 5000, ":" * 9, "`" * 7):
        assert isinstance(bare_candidates(text), tuple)
