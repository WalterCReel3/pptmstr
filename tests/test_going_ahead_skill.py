"""
The shipped skill ``pptmstr-going-ahead``: the narrowed "go ahead" rule of
planning/2026-11-30-decisions-reach-the-operator.md C.6, which every lead loads.
It is in the plugin directory, its frontmatter has the shape the other shipped
skills have, the gate admits it, the briefing's spelling of it is the shipped
name, and its body keeps each guard C.4 and C.5 argued for.
"""

from __future__ import annotations

from pathlib import Path

from pptmstr import plugins, templates

SLUG = "pptmstr-going-ahead"


def _skill() -> Path:
    return plugins.root() / "skills" / SLUG / "SKILL.md"


def _split() -> tuple[dict[str, str], str]:
    text = _skill().read_text()
    assert text.startswith("---\n")
    head, sep, body = text[4:].partition("\n---\n")
    assert sep, "no closing ---"
    fields: dict[str, str] = {}
    for line in head.splitlines():
        key, colon, value = line.partition(": ")
        assert colon and key.isidentifier() and value.strip(), line
        fields[key] = value
    return fields, body


def _told(text: str) -> str:
    return " ".join(text.replace("**", "").replace("`", "").split())


def test_the_skill_ships_and_the_gate_admits_it() -> None:
    assert _skill().is_file()
    assert plugins.GOING_AHEAD == SLUG
    assert f"{plugins.NAME}:{SLUG}" in plugins.SKILLS
    assert templates.GOING_AHEAD_SKILL == f"{plugins.NAME}:{SLUG}"


def test_its_frontmatter_is_name_and_description_only() -> None:
    fields, _ = _split()
    assert set(fields) == {"name", "description"}
    assert fields["name"] == SLUG
    assert ": " not in fields["description"], "': ' inside a plain YAML scalar fails to parse"


def test_it_says_when_to_load_it_in_the_description_and_the_body() -> None:
    """
    The lead's decision on skill-ahead: at launch, before raising a decision or
    asking for a command, and before every complete_task.
    """
    fields, body = _split()
    for text in (fields["description"], _told(body)):
        assert "starts or is resumed" in text
        assert "before every raise_decision or request_command" in text
        assert "before every complete_task" in text


def test_it_keeps_every_guard_of_the_narrowed_rule() -> None:
    told = _told(_split()[1])
    for said in (
        # (a): approved, local, undoable; the board alone approves nothing.
        "Work that depends on no open question or command request goes ahead now, "
        "if it is already approved",
        "being on the board does not approve it",
        "stays inside your worktree",
        "can be undone",
        # (c) and risk 4: no outward or irreversible act because nothing blocks it.
        "Nothing else goes ahead because nothing blocks it",
        "no push, post, deletion outside the worktree, or account or permission change",
        # (d) as briefing: a hold wins over ready().
        "nothing an operator's hold covers, even when the board shows it ready",
        # Operator-only asks, at once, by the session whose work waits (risk 14).
        "What only the operator can do is asked at once",
        "by the session whose work waits",
        "never left as a sentence in a file",
        "withdraw_decision",
        "withdraw_command",
        # (b) and (e).
        "names that question's or request's id on its task",
        "stays uncommitted or in its own commit",
        "your result says what changes if the answer or the command's outcome differs",
        # Risk 12.
        "Read your inbox before you complete",
        # The must-not-break: the rule widens no policy.
        "It grants nothing your session's policy does not",
    ):
        assert said in told, said


def test_a_session_told_to_wait_is_held() -> None:
    """
    skill-ahead2: a restart that narrowed the mode says to wait and make no
    calls, and this skill opens with what "goes ahead now". It says first that
    such a notice is a hold, and its load line excepts it.
    """
    fields, body = _split()
    told = _told(body)
    hold = (
        "A restart or message that tells you to wait is a hold: until the operator "
        "writes again, nothing goes ahead and you make no call but to "
        "say you are waiting."
    )
    assert hold in told
    assert told.index(hold) < told.index("goes ahead now")
    for text in (fields["description"], told):
        assert "unless it opens by telling you to wait" in text


def test_it_never_tells_a_lead_to_commit() -> None:
    """
    C.6 said "stays in its own commit". Every lead loads this, including one an
    operator told not to commit, so it says the commit is one of two places and
    not an instruction.
    """
    told = _told(_split()[1])
    assert "stays in its own commit" not in told


def test_it_stays_short() -> None:
    """
    Every lead loads it at launch and again before every raise and completion.
    The bound has room for the hold clause skill-ahead2 added and for the one
    bullet on spending the operator's attention (tests/test_guidance_text.py),
    and little more.
    """
    assert len(_split()[1].split()) <= 370


def test_it_runs_nothing_as_it_loads() -> None:
    assert "!`" not in _skill().read_text()
