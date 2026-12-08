"""
A decision reaches the operator standing on its own: ``situation``, ``options``
and ``sources`` are required of a raise, an irreversible decision cannot be
raised as already taken, and an open decision cannot be cited as a source.

The design is planning/2026-11-30-decisions-reach-the-operator.md, A.2 (R1 to
R5) and A.5 (R8). Drawing the fields is ``ui/decision_view``'s and is not tested
here; what is tested is that a raise is refused by field name, that what is filed
is what was asked, and that a decision logged before the fields restores as one
raised before them and never as one whose asker said nothing.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest

from pptmstr import boardfacts, boardlog
from pptmstr.boardlog import Raised
from pptmstr.bus import _sources_refusal
from pptmstr.command import Command
from pptmstr.intents import DecisionAnswered, DecisionRaised, TaskDeclared
from pptmstr.journal import codec
from pptmstr.model import (
    MAX_DECISION_CHOICE_CHARS,
    MAX_DECISION_CONSEQUENCE_CHARS,
    MAX_DECISION_SOURCES,
    MAX_DECISION_TEXT_CHARS,
    MAX_ID_CHARS,
    RAISED_BEFORE_THE_FIELD,
    Concern,
    Decision,
    DecisionOption,
    NodeId,
    Snapshot,
    Standing,
    Task,
    options_read,
    source_kinds,
)
from pptmstr.store import Store
from tests.test_bus import _ASKED, DEV, LEAD, QA, _claimed, _live_bus, _team

OTHER_LEAD: NodeId = ("sess-2", None)

_KEEP_REVERSE = [
    {"choice": "keep it", "consequence": "nothing changes for you"},
    {"choice": "reverse it", "consequence": "the migration is run down; you approve one command"},
]


def _raise(store: Store, sender: NodeId = DEV, **given: object) -> str:
    with _live_bus() as bus:
        return bus.call(store, "raise_decision", {**_ASKED, **given}, sender=sender)


def _refused(said: str, store: Store, says: str) -> None:
    assert said.startswith("The decision was NOT raised."), said
    assert says in said, said
    assert store.snapshot().decisions == {}


# -- R1, R2, R3: each field is required, and a refusal names it ----------------------


def _without(name: str) -> dict[str, object]:
    return {k: v for k, v in _ASKED.items() if k != name}


@pytest.mark.parametrize(
    ("asked", "says"),
    [
        # A call with no situation to read is the shape that has a body, and is told so.
        ({**_ASKED, "situation": " \n "}, "body is what this is about"),
        (
            {**_ASKED, "situation": "s" * (MAX_DECISION_TEXT_CHARS + 1)},
            f"situation is {MAX_DECISION_TEXT_CHARS + 1} characters",
        ),
        ({**_ASKED, "options": "keep it or reverse it"}, "options is a list of"),
        ({**_ASKED, "options": [_KEEP_REVERSE[0], 7]}, "options[2] is not an object"),
        ({**_ASKED, "options": _KEEP_REVERSE[:1]}, "options has 1 choice and needs 2 to 4"),
        ({**_ASKED, "options": []}, "options has 0 choices and needs 2 to 4"),
        (
            {**_ASKED, "options": _KEEP_REVERSE * 2 + _KEEP_REVERSE[:1]},
            "options has 5 choices and needs 2 to 4. Put the comparison in a file and "
            "name the path in sources",
        ),
        (
            {**_ASKED, "options": [_KEEP_REVERSE[0], {"choice": "reverse it"}]},
            "options[2] has no consequence",
        ),
        (
            {**_ASKED, "options": [_KEEP_REVERSE[0], {"choice": " ", "consequence": "x"}]},
            "options[2] has no choice",
        ),
        ({**_ASKED, "options": [_KEEP_REVERSE[0], "reverse it"]}, "options[2] is not an object"),
        (
            {
                **_ASKED,
                "options": [
                    _KEEP_REVERSE[0],
                    {"choice": "r", "consequence": "c" * (MAX_DECISION_CONSEQUENCE_CHARS + 1)},
                ],
            },
            f"options[2].consequence is {MAX_DECISION_CONSEQUENCE_CHARS + 1} characters",
        ),
        (
            {
                **_ASKED,
                "options": [
                    {"choice": "k" * (MAX_DECISION_CHOICE_CHARS + 1), "consequence": "c"},
                    _KEEP_REVERSE[1],
                ],
            },
            f"options[1].choice is {MAX_DECISION_CHOICE_CHARS + 1} characters",
        ),
        ({**_ASKED, "sources": ["the message from the reviewer"]}, "is not an id or a path"),
        (
            {**_ASKED, "sources": [f"planning/f{n}.md" for n in range(MAX_DECISION_SOURCES + 1)]},
            f"sources names {MAX_DECISION_SOURCES + 1} items and the limit is "
            f"{MAX_DECISION_SOURCES}",
        ),
        (
            {**_ASKED, "sources": ["p/" + "x" * MAX_ID_CHARS]},
            f"an entry of sources is {MAX_ID_CHARS + 2} characters and the limit is "
            f"{MAX_ID_CHARS}",
        ),
        ({**_ASKED, "sources": [3]}, "an entry of sources is not text"),
    ],
)
def test_a_raise_missing_or_misstating_a_field_is_refused_naming_it(
    asked: dict[str, object], says: str
) -> None:
    store = Store()
    _team(store)
    with _live_bus() as bus:
        said = bus.call(store, "raise_decision", asked, sender=DEV)
    _refused(said, store, says)


def test_the_fields_are_filed_as_asked() -> None:
    store = Store()
    _claimed(store, "t1")
    said = _raise(
        store,
        situation="  The migration was half run.\n",
        options=[{"choice": " keep it ", "consequence": " nothing "}, _KEEP_REVERSE[1]],
        sources=["t1", "planning/x.md", "t1"],
    )
    (made,) = store.snapshot().decisions.values()
    assert said.startswith(f"Decision {made.id} is in front of the operator")
    # Texts kept as written, as every other text on a decision is.
    assert made.situation == "  The migration was half run.\n"
    assert made.options == (
        DecisionOption(" keep it ", " nothing "),
        DecisionOption("reverse it", _KEEP_REVERSE[1]["consequence"]),
    )
    # Ids are trimmed and listed once, as ``blocks`` is.
    assert made.sources == ("t1", "planning/x.md")
    assert made.predates == ()


@pytest.mark.parametrize("given", [[], "[]", " [ ] "])
def test_an_empty_sources_is_a_statement_and_is_filed_as_one(given: object) -> None:
    """
    ``[]`` follows ``blocks``: "rests on nothing the operator did not see". It
    is filed as an empty tuple, never as None, which is the decision raised
    before the field. ``"[]"`` is the same list sent as JSON text, as options
    may be.
    """
    store = Store()
    _team(store)
    said = _raise(store, sources=given)
    assert said.startswith("Decision "), said
    (made,) = store.snapshot().decisions.values()
    assert made.sources == () and "sources" not in made.predates


def test_sources_sent_as_json_text_are_read_as_the_list() -> None:
    store = Store()
    _claimed(store, "t1")
    _raise(store, sources=json.dumps(["t1", "planning/x.md"]))
    (made,) = store.snapshot().decisions.values()
    assert made.sources == ("t1", "planning/x.md")


# Every top-level value of the wrong type, through the real server: none may be
# refused in the validator's words, which name no field.
@pytest.mark.parametrize(
    ("name", "value", "says"),
    [
        ("options", 5, "options is a list of"),
        ("options", {}, "options is a list of"),
        ("options", True, "options is a list of"),
        ("options", None, "options is required"),
        # A null or a blank string says nothing: only [] states "rests on nothing".
        ("sources", None, "sources is null, which states nothing."),
        ("sources", "", "sources is blank, which states nothing."),
        ("sources", "  ", "sources is blank, which states nothing."),
        ("sources", {}, "sources is not a list"),
        ("sources", 5, "sources is not a list"),
        ("sources", True, "sources is not a list"),
    ],
)
def test_a_field_of_the_wrong_type_is_refused_naming_it(
    name: str, value: object, says: str
) -> None:
    store = Store()
    _team(store)
    given: dict[str, Any] = {name: value}
    said = _raise(store, **given)
    _refused(said, store, says)
    if name == "sources":
        assert "Give [] when it rests on nothing the operator did not see" in said


def test_options_sent_as_json_text_are_read_as_the_list() -> None:
    store = Store()
    _team(store)
    _raise(store, options=json.dumps(_KEEP_REVERSE))
    (made,) = store.snapshot().decisions.values()
    assert [o.choice for o in made.options] == ["keep it", "reverse it"]


_TOO_DEEP = "[" * 100_000 + "]" * 100_000


_REAL = json.loads


def _nested(depth: int) -> list[Any]:
    deep: list[Any] = []
    for _ in range(depth):
        deep = [deep]
    return deep


def _parser_answers(monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    """
    Fix what ``json.loads`` makes of ``_TOO_DEEP``, which the interpreter decides:
    3.11 raises RecursionError and 3.14, whose guard follows the real stack,
    parses it. ``"raises"`` and ``"parses"`` force either answer so both are
    held wherever the tests run; ``"as the interpreter does"`` leaves it.
    """
    if how == "as the interpreter does":
        return

    def loads(text: Any, *args: Any, **kwargs: Any) -> Any:
        if text != _TOO_DEEP:
            return _REAL(text, *args, **kwargs)
        if how == "raises":
            raise RecursionError
        return _nested(50)

    monkeypatch.setattr(json, "loads", loads)


_HOW = ["as the interpreter does", "raises", "parses"]


@pytest.mark.parametrize("how", _HOW)
@pytest.mark.parametrize(
    ("name", "says"),
    [
        ("options", ("options is a list of",)),
        (
            "sources",
            (
                "an entry of sources is 200000 characters",  # text that does not parse: one entry
                "an entry of sources is not text",  # text that parses: a list of one list
            ),
        ),
    ],
)
def test_json_text_nested_too_deep_is_refused_by_name_whether_or_not_it_parses(
    monkeypatch: pytest.MonkeyPatch, name: str, says: tuple[str, ...], how: str
) -> None:
    """
    ``json.loads`` raises RecursionError, not ValueError, on text nested past
    the interpreter's limit: the handler refuses it like any other unreadable
    text rather than raising. Sources text that does not parse is one bare
    entry, so it is refused as one too long to be an id or a path. Where the
    interpreter parses it, it is a list holding a list, which is no option and
    no source, and is refused as that.
    """
    _parser_answers(monkeypatch, how)
    store = Store()
    _team(store)
    given: dict[str, Any] = {name: _TOO_DEEP}
    said = _raise(store, **given)
    assert said.startswith("The decision was NOT raised."), said
    assert any(one in said for one in says), said
    assert store.snapshot().decisions == {}


@pytest.mark.parametrize("how", _HOW)
def test_options_read_refuses_text_nested_too_deep_whether_or_not_it_parses(
    monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """
    The gate reads options by the same function, so it cannot raise there either.
    Text that does not parse is not a list (``offered`` is None); text that does
    is a list whose one entry is no option (``texts`` is None), and the options
    as filed are None either way.
    """
    _parser_answers(monkeypatch, how)
    read = options_read(_TOO_DEEP)
    assert read.given and read.options is None
    if read.offered is not None:
        assert how != "raises"
        assert [entry.texts for entry in read.offered] == [None]


def test_a_bare_string_source_is_one_id() -> None:
    store = Store()
    _claimed(store, "t1")
    _raise(store, sources=" t1 ")
    (made,) = store.snapshot().decisions.values()
    assert made.sources == ("t1",)


@pytest.mark.parametrize(
    ("name", "says"),
    [
        ("situation", "body is what this is about"),
        ("options", "options is required"),
        ("sources", "sources is required"),
    ],
)
def test_the_handler_refuses_a_missing_field_by_name_too(name: str, says: str) -> None:
    """
    For a call the schema did not check first: the handler is what holds the
    rule, and the schema's ``required`` is what the model is shown.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.bus import raise_decision

    said = asyncio.run(raise_decision(None, Bridge(), DEV, _without(name)))  # type: ignore[arg-type]
    assert said.startswith("The decision was NOT raised.") and says in said, said


def test_the_schema_requires_what_both_shapes_need_and_the_handler_requires_the_rest() -> None:
    """
    ``body`` and ``if_unanswered`` are required, and the schema does not list them:
    the server checks ``required`` before the handler, so it would refuse a call
    for one alone and hold back the call's other problems, and a session holding
    the schema from before ``body`` sends ``situation`` instead and must still get
    through (``bus.RAISE_DECISION_REQUIRED``). The handler names each.
    """
    import jsonschema

    from pptmstr.bus import RAISE_DECISION_REQUIRED
    from tests.test_bus import DOCUMENTED_CALLS, _announced_schemas

    schema = _announced_schemas(contained=False)["raise_decision"]
    required = schema["required"]
    assert isinstance(required, list)
    assert set(required) < set(RAISE_DECISION_REQUIRED)
    assert set(RAISE_DECISION_REQUIRED) - set(required) == {"body", "if_unanswered"}
    documented = DOCUMENTED_CALLS["raise_decision"]
    for name in required:
        args = {k: v for k, v in documented.items() if k != name}
        # The server's refusal, ahead of the handler's; it names the field.
        said = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(args)]
        assert said == [f"'{name}' is a required property"], said
    # The older shape passes the schema and is the handler's to read.
    older = {k: v for k, v in _ASKED.items() if k != "body"}
    assert not list(jsonschema.Draft202012Validator(schema).iter_errors(older))
    # Any value at all reaches the handler, which names the field it refuses;
    # the validator's type sentence ("None is not of type ...") names none.
    properties = schema["properties"]
    assert isinstance(properties, dict)
    for name in ("options", "sources"):
        assert "type" not in properties[name], name
        value: object
        for value in ([], "t1", "[]", None, {}, 5, True):
            args = {**documented, name: value}
            assert not list(jsonschema.Draft202012Validator(schema).iter_errors(args)), args


# -- R5: an irreversible decision is not ratified after the fact ---------------------


@pytest.mark.parametrize(
    ("standing", "reversible", "refused"),
    [
        ("taken", False, True),
        ("taken", "no", True),
        # O1: unstated is drawn as unstated and not refused, so agents are not
        # taught to write true.
        ("taken", None, False),
        ("taken", True, False),
        ("operators", False, False),
    ],
)
def test_a_taken_decision_that_cannot_be_undone_is_refused(
    standing: str, reversible: object, refused: bool
) -> None:
    store = Store()
    _team(store)
    said = _raise(store, standing=standing, reversible=reversible)
    if refused:
        _refused(said, store, "A decision that cannot be undone cannot be ratified after the fact")
        assert "raise it as 'operators'" in said
    else:
        (made,) = store.snapshot().decisions.values()
        assert made.standing is Standing(standing)


# -- R3 and R8: each source is one the asker can read, and none is still open --------


def test_a_source_nothing_answers_to_is_refused_by_name() -> None:
    store = Store()
    _claimed(store, "t1")
    said = _raise(
        store, sources=["t1", "dq-0123456789ab", "c-0123456789ab", "not-a-task", "t-0badf00d"]
    )
    _refused(
        said,
        store,
        "sources names dq-0123456789ab, c-0123456789ab, not-a-task, t-0badf00d, and "
        "nothing you can read answers to",
    )


def test_an_open_decision_cited_as_a_source_is_refused_and_one_that_ended_is_not() -> None:
    """
    R8: the session whose work waits raises it, and anyone else points at it.
    A copy would be two rows for one question, with two answers possible.
    """
    store = Store()
    _team(store)
    first = _raise(store)
    (open_one,) = store.snapshot().decisions
    assert open_one in first

    said = _raise(store, sender=LEAD, sources=[open_one])
    assert said.startswith("The decision was NOT raised.")
    assert f"sources names {open_one}, which is already in front of the operator" in said
    assert "Name its id in your reply instead of raising a copy" in said
    assert len(store.snapshot().decisions) == 1

    store.apply(DecisionAnswered(open_one, "yes"))
    said = _raise(store, sender=LEAD, sources=[open_one])
    assert said.startswith("Decision "), said
    assert len(store.snapshot().decisions) == 2


def test_a_decision_the_asker_cannot_read_is_unknown_even_when_open() -> None:
    """
    A worker reads only its own decisions. Being told "already in front of the
    operator" about a sibling's would say what it cannot read, so it is told
    the id answers to nothing it can read.
    """
    store = Store()
    _team(store)
    _raise(store, sender=QA)
    (theirs,) = store.snapshot().decisions
    said = _raise(store, sender=DEV, sources=[theirs])
    assert f"sources names {theirs}, and nothing you can read answers to" in said
    assert "already in front of the operator" not in said


def test_paths_are_named_and_not_checked() -> None:
    store = Store()
    _team(store)
    _raise(store, sources=["planning/2026-11-30-decisions-reach-the-operator.md", "Makefile.in"])
    (made,) = store.snapshot().decisions.values()
    assert made.sources == ("planning/2026-11-30-decisions-reach-the-operator.md", "Makefile.in")


def test_an_id_with_a_dot_after_it_is_checked_as_the_id_and_not_named_as_a_path() -> None:
    """
    R3 and R8 by what an entry resolves to: "dq-<open id>." is not a file, and
    letting it through as one would file a copy of an open decision unchecked.
    """
    store = Store()
    _team(store)
    _raise(store)
    (open_one,) = store.snapshot().decisions
    for entry in (f"{open_one}.", f"{open_one}/"):
        said = _raise(store, sender=LEAD, sources=[entry])
        _refused_as_open(said, open_one)
    for entry in ("c-0123456789ab.", "t-0badf00d.md"):
        said = _raise(store, sender=LEAD, sources=[entry])
        unknown = f"sources names {entry}, and nothing you can read answers to"
        assert said.startswith("The decision was NOT raised.") and unknown in said, said
    assert len(store.snapshot().decisions) == 1
    # A name that only begins like an id is a path.
    said = _raise(store, sender=LEAD, sources=["dq-notes.md", "c-api/README"])
    assert said.startswith("Decision "), said


_DOT_SLASH = 'A file named like an id is given with "./" before it.'


def test_an_id_shaped_file_name_is_told_to_prefix_dot_slash_and_that_works() -> None:
    store = Store()
    _team(store)
    for entry in ("t-0badf00d.md", "c-0123456789ab.txt", "dq-0123456789ab/notes"):
        said = _raise(store, sources=[entry])
        _refused(said, store, f"sources names {entry}, and nothing you can read answers to")
        assert _DOT_SLASH in said, said
    said = _raise(store, sources=["./t-0badf00d.md", "./c-0123456789ab.txt"])
    assert said.startswith("Decision "), said
    (made,) = store.snapshot().decisions.values()
    assert made.sources == ("./t-0badf00d.md", "./c-0123456789ab.txt")


@pytest.mark.parametrize("entry", ["t-0badf00d", "not-a-task", "dq-0123456789ab"])
def test_an_unknown_id_with_nothing_after_it_is_not_told_about_files(entry: str) -> None:
    store = Store()
    _team(store)
    said = _raise(store, sources=[entry])
    _refused(said, store, f"sources names {entry}, and nothing you can read answers to")
    assert _DOT_SLASH not in said, said


def _refused_as_open(said: str, open_one: str) -> None:
    """R8's refusal, naming the open decision's id, and never the "./" advice."""
    assert said.startswith("The decision was NOT raised."), said
    assert f"sources names {open_one}, which is already in front of the operator" in said, said
    assert _DOT_SLASH not in said, said


@pytest.mark.parametrize(
    "spelled", ["./{}", "./{}.", "{}.", "{},", "./{}/", "{}/notes.md", "./{}/notes.md"]
)
def test_an_open_decision_is_refused_under_r8_however_it_is_spelled(spelled: str) -> None:
    """
    "./" is how a file named like an id is given, and is not a way past R8: an
    entry whose id-shaped part names a real decision is that decision's, so an
    open one is refused as one, and the "./" advice, which would not get it
    through, is never given for it.
    """
    store = Store()
    _team(store)
    _raise(store)
    (open_one,) = store.snapshot().decisions
    said = _raise(store, sender=LEAD, sources=[spelled.format(open_one)])
    _refused_as_open(said, open_one)
    assert len(store.snapshot().decisions) == 1


@pytest.mark.parametrize("spelled", ["./{}", "./{}.", "{}.", " ./{}; "])
def test_an_ended_decision_given_with_dot_slash_or_a_stray_dot_is_filed_as_the_decision(
    spelled: str,
) -> None:
    store = Store()
    _team(store)
    _raise(store)
    (ended,) = store.snapshot().decisions
    store.apply(DecisionAnswered(ended, "yes"))
    said = _raise(store, sender=LEAD, sources=[spelled.format(ended), ended])
    assert said.startswith("Decision "), said
    (made,) = (d for d in store.snapshot().decisions.values() if d.id != ended)
    # Filed as the id it names, once: the pane draws it as the decision, not a file.
    assert made.sources == (ended,)
    assert source_kinds(store.snapshot(), LEAD, made.sources) == ("decision",)


def test_a_task_given_with_dot_slash_is_the_task() -> None:
    store = Store()
    _claimed(store, "t1")
    said = _raise(store, sources=["./t1", "./t1."])
    assert said.startswith("Decision "), said
    (made,) = store.snapshot().decisions.values()
    assert made.sources == ("t1",)


def test_an_id_shaped_name_whose_id_names_nothing_stays_a_path() -> None:
    store = Store()
    _team(store)
    snap = store.snapshot()
    entries = ("./t-0badf00d.md", "./c-0123456789ab.txt", "./dq-0123456789ab/notes")
    assert source_kinds(snap, DEV, entries) == ("path", "path", "path")
    said = _raise(store, sources=list(entries))
    assert said.startswith("Decision "), said
    (made,) = store.snapshot().decisions.values()
    assert made.sources == entries


@pytest.mark.parametrize(
    "entry",
    [
        "./dq-0123456789ab",
        "./dq-0123456789ab.",
        "dq-0123456789ab.",
        "./c-0123456789ab/",
        "t-0badf00d,",
        "./t-0badf00d;",
        "./cmd-20261130T120000Z-0123456789ab.",
    ],
)
def test_an_entry_that_is_exactly_an_id_is_never_a_path_nor_told_about_files(
    entry: str,
) -> None:
    """
    Minus "./" and stray marks, an entry that is exactly a minted id is read
    as that id whether or not it names anything, so "./" does not make it a
    path, and the "./" advice, which would not get it through, is not given.
    """
    store = Store()
    _team(store)
    assert source_kinds(store.snapshot(), DEV, (entry,)) == ("unknown",)
    said = _raise(store, sources=[entry])
    _refused(said, store, f"sources names {entry}, and nothing you can read answers to")
    assert _DOT_SLASH not in said, said


def test_an_id_with_more_after_it_naming_a_real_item_gets_no_dot_slash_advice() -> None:
    """
    A minted id that names something the asker reads, with more after it than
    a stray mark, is a misspelling of that item and not a file: refused as
    unknown, and not told "./", which would not get it through.
    """
    store = Store()
    _team(store)
    _raise(store)
    (ended,) = store.snapshot().decisions
    store.apply(DecisionAnswered(ended, "yes"))
    for entry in (f"{ended}/notes.md", f"{ended}.md", f"./{ended}/notes.md"):
        said = _raise(store, sender=LEAD, sources=[entry])
        assert said.startswith("The decision was NOT raised."), said
        assert f"sources names {entry}, and nothing you can read answers to" in said, said
        assert _DOT_SLASH not in said, said
    # The hint still comes for one whose id names nothing, alongside it.
    said = _raise(store, sender=LEAD, sources=[f"{ended}.md", "t-0badf00d.md"])
    assert _DOT_SLASH in said, said


@pytest.mark.parametrize("spelled", ["{}", "./{}", "./{}.", "{}.", "./{}/", " ./{}; "])
def test_an_open_decision_the_asker_cannot_read_is_not_disclosed_by_spelling(
    spelled: str,
) -> None:
    """
    Spelling does not change what the asker may read, and is not a way past
    R8: a sibling's open decision, however it is spelled, is refused exactly
    as a decision id that names nothing is, so the refusal cannot tell the two
    apart and neither entry is filed.
    """
    store = Store()
    _team(store)
    _raise(store, sender=QA)
    (theirs,) = store.snapshot().decisions
    nothing = "dq-0123456789ab"
    assert nothing != theirs and nothing not in store.snapshot().decisions

    refusals = []
    for named in (theirs, nothing):
        entry = spelled.format(named)
        assert source_kinds(store.snapshot(), DEV, (entry.strip(),)) == ("unknown",)
        said = _raise(store, sender=DEV, sources=[entry])
        assert said.startswith("The decision was NOT raised."), said
        assert "already in front of the operator" not in said
        refusals.append(said.replace(named, "<id>"))
    assert refusals[0] == refusals[1]
    assert len(store.snapshot().decisions) == 1


def test_a_task_whose_id_has_a_dot_is_a_task_to_bus_and_pane_alike() -> None:
    store = Store()
    _claimed(store, "v1.2-fix")
    _raise(store, sources=["v1.2-fix", "notes/v1.2.md"])
    (made,) = store.snapshot().decisions.values()
    assert made.sources == ("v1.2-fix", "notes/v1.2.md")
    snap = store.snapshot()
    assert source_kinds(snap, DEV, made.sources) == ("task", "path")
    # Another session's board is not this asker's: there it is only a path.
    assert source_kinds(snap, OTHER_LEAD, ("v1.2-fix",)) == ("path",)


def _snapshot_with(store: Store, **maps: Any) -> Snapshot:
    return dataclasses.replace(store.snapshot(), **maps)


def _command(cid: str, asker: NodeId) -> Command:
    return Command(id=cid, asker=asker, asked="make", reason="r", expects="e", asked_at=1.0)


def test_what_each_kind_of_id_is_checked_against() -> None:
    """
    The pure check, over one snapshot: a team concern of the asker's session, a
    peer message only for the lead of a session it was sent from or to, a
    command the asker may read, a task on its board.
    """
    store = Store()
    _claimed(store, "t1")
    team_note = Concern(
        id="c-000000000001", sender=QA, recipient=LEAD, subject="s", body="b",
        posted_at=1.0, channel=None,
    )  # fmt: skip
    elsewhere = dataclasses.replace(team_note, id="c-000000000002", sender=OTHER_LEAD,
                                    recipient=("sess-2", "w"))  # fmt: skip
    peer = Concern(
        id="c-000000000003", sender=OTHER_LEAD, recipient=LEAD, subject="s", body="b",
        posted_at=1.0, channel="brand", link="k1",
    )  # fmt: skip
    mine = "cmd-20261130T120000Z-000000000001"
    lead_cmd = "cmd-20261130T120000Z-000000000002"
    snap = _snapshot_with(
        store,
        concerns={c.id: c for c in (team_note, elsewhere, peer)},
        commands={mine: _command(mine, DEV), lead_cmd: _command(lead_cmd, LEAD)},
    )

    def refusal(me: NodeId, *sources: str) -> str | None:
        return _sources_refusal(snap, me, sources)

    assert source_kinds(snap, DEV, ("t1", team_note.id, mine, "a/b", "t2")) == (
        "task",
        "message",
        "command",
        "path",
        "unknown",
    )
    assert refusal(DEV, "t1", team_note.id, mine, "a/b") is None
    assert refusal(LEAD, peer.id, lead_cmd, mine) is None
    assert refusal(DEV, peer.id) is not None, "a worker reads no peer message"
    assert refusal(LEAD, elsewhere.id) is not None, "another session's team mail"
    assert refusal(DEV, lead_cmd) is not None, "a worker reads only its own commands"
    assert refusal(DEV, "t2") is not None, "not on the asker's board"


# -- the record, written and restored ------------------------------------------------


def _raised_through_the_store(**fields: object) -> tuple[Decision, tuple[boardfacts.Fact, ...]]:
    store = Store()
    _team(store)
    store.apply(TaskDeclared(Task(id="t1", title="do t1"), node_id=LEAD))
    before = store.snapshot()
    decision = Decision(
        id="dq-0000000000aa",
        asker=DEV,
        question="q",
        blocks=(),
        if_unanswered="u",
        evidence="",
        recommendation="",
        standing=Standing.TAKEN,
        reversible=True,
        raised_at=0.0,
        **fields,  # type: ignore[arg-type]
    )
    intent = DecisionRaised(node_id=DEV, decision=decision, at=5.0)
    store.apply(intent, now=5.0)
    after = store.snapshot()
    return after.decisions[decision.id], boardfacts.outcomes(before, intent, after, 5.0)


def test_the_fields_are_logged_and_restored_whole() -> None:
    options = (DecisionOption("keep it", "nothing"), DecisionOption("reverse it", "one command"))
    filed, facts = _raised_through_the_store(
        situation="what is going on", options=options, sources=("t1", "a/b.md")
    )
    ((_, record),) = [(f.session_id, f.record) for f in facts]
    assert isinstance(record, Raised)
    assert codec.decode(codec.encode(record), boardlog.KINDS) == record
    (restored,) = boardlog.restore((record,)).decisions
    assert restored.situation == "what is going on"
    assert restored.options == options
    assert restored.sources == ("t1", "a/b.md")
    assert (filed.situation, filed.options, filed.sources) == (
        restored.situation,
        restored.options,
        restored.sources,
    )


def test_an_empty_sources_survives_the_log_as_a_statement() -> None:
    _, facts = _raised_through_the_store(
        situation="s", options=(DecisionOption("a", "b"), DecisionOption("c", "d")), sources=()
    )
    (fact,) = facts
    again = codec.decode(codec.encode(fact.record), boardlog.KINDS)
    (restored,) = boardlog.restore((again,)).decisions  # type: ignore[arg-type]
    assert restored.sources == ()


def test_a_decision_logged_before_the_fields_restores_as_raised_before_them() -> None:
    """
    The must-not-break of dq-fields: a ``decision-raised`` with none of the new
    keys -- every one written before them -- restores, and says which fields it
    predates rather than reading as an asker who had nothing to say.
    """
    old = (
        '{"kind": "decision-raised", "at": 10, "decision_id": "dq-0000000000bb", '
        '"asker": "builder", "question": "q", "standing": "taken", '
        f'"reversible": {json.dumps(False)}}}\n'
    )
    record = codec.decode(old, boardlog.KINDS)
    assert isinstance(record, Raised)
    board = boardlog.restore((record,))
    assert not board.short
    (restored,) = board.decisions
    assert (restored.situation, restored.options, restored.sources) == ("", (), None)
    # A logged taken-and-irreversible decision is restored as logged: R5 refuses
    # a raise, and refuses nothing the log already holds.
    assert restored.standing == "taken" and restored.reversible is False

    restored_model = dataclasses.replace(
        _raised_through_the_store()[0],
        situation=restored.situation,
        options=restored.options,
        sources=restored.sources,
    )
    assert restored_model.predates == ("situation", "options", "sources")
    assert RAISED_BEFORE_THE_FIELD == "raised before this field existed"


def test_a_decision_built_without_the_fields_predates_all_three() -> None:
    filed, _ = _raised_through_the_store()
    assert filed.predates == ("situation", "options", "sources")
    stated, _ = _raised_through_the_store(
        situation="s", options=(DecisionOption("a", "b"), DecisionOption("c", "d")), sources=()
    )
    assert stated.predates == ()


def test_a_restored_decision_reaches_the_store_with_its_fields() -> None:
    """
    Through ``store.restore``'s placement, which builds the model record field
    by field: a field the log carries and that step drops would restore every
    new decision as one raised before the field.
    """
    from pptmstr.boardlog import Clock
    from pptmstr.intents import BoardRestored

    options = (DecisionOption("keep it", "nothing"), DecisionOption("reverse it", "one command"))
    _, facts = _raised_through_the_store(situation="s", options=options, sources=("a/b.md",))
    (fact,) = facts
    board = boardlog.restore((fact.record,))  # type: ignore[arg-type]
    store = Store()
    _team(store)
    store.apply(BoardRestored(fact.session_id, board, Clock(wall=5_000.0, monotonic=100.0)))
    (decision,) = store.snapshot().decisions.values()
    assert (decision.situation, decision.options, decision.sources) == ("s", options, ("a/b.md",))
