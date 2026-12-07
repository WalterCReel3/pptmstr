"""
What agents are told about spending the operator's attention
(planning/2026-12-03-the-operator-keeps-one-question-in-view.md, Part 7): ask in
the reply while the operator is in the conversation, one question at a time, in
the operator's terms, and keep it in front of them until it is answered. The
text lives in three places, the going-ahead skill, the role text and two tool
descriptions, and each is held to the same clauses here.

Every clause is a behaviour that is built: the card pins a raised decision above
the composer (``ui.question_card``), and ``raise_decision`` takes one Markdown
body. The guidance never tells an agent to withhold what its gate asks.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from pptmstr import bus, model, plugins, templates
from pptmstr.gate.policy import Policy
from pptmstr.replies import Tool
from pptmstr.templates import FEATURE, RESEARCH, SOLO, Role, lead_briefing, worker_prompt


def _told(text: str) -> str:
    return " ".join(text.replace("**", "").replace("`", "").split())


def _skill() -> str:
    return _told((plugins.root() / "skills" / "pptmstr-going-ahead" / "SKILL.md").read_text())


def _tool(name: str) -> Tool[Any]:
    return {spec.name: spec for spec in bus.TOOLS}[name]


_ASKING = (
    "ask in your reply",
    "raise_decision is for when nobody is in the conversation or the ask must outlive it",
    "Ask one question at a time",
    "ids and internal names kept to the evidence",
    "not what you can settle yourself within the going-ahead rule",
    "end every reply with it in one line",
    "re-list a queue",
    "does not repeat it",
    "answer in one line, not a recap",
    "None of this narrows what your gate asks",
)


def test_the_skill_says_where_to_ask_and_how_much() -> None:
    told = _skill()
    for said in (
        "in your reply while the operator is writing to you",
        "raise_decision is for when nobody is in the conversation or the ask must outlive it",
        "The operator's attention is the scarce thing",
        "a question is not done until it is answered",
        "Ask one at a time",
        "ids and internal names kept to the evidence",
        "never what you can settle yourself under the rule above",
        "every reply ends with it in one line",
        "re-list no queue",
        "A raised decision is pinned above the operator's input, so no report repeats it",
        "gets one line, not a recap",
    ):
        assert said in told, said


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [SOLO, FEATURE, RESEARCH])
def test_every_lead_reads_the_asking_paragraph_once(
    template: templates.WorkTemplate, policy: Policy, contained: bool
) -> None:
    told = _told(lead_briefing(template, policy, contained))
    assert told.count("## Asking the operator") == 1
    paragraph = _told("\n".join(templates._asking_lines()))
    assert told.count(paragraph) == 1
    for said in _ASKING:
        assert said in paragraph, said


def test_the_asking_paragraph_follows_the_going_ahead_paragraph() -> None:
    told = _told(lead_briefing(FEATURE, Policy.STRICT))
    assert told.index("skill when your session starts") < told.index("## Asking the operator")


@pytest.mark.parametrize("policy", list(Policy))
def test_the_rule_never_widens_what_is_settled_or_withholds_what_the_gate_asks(
    policy: Policy,
) -> None:
    """
    "Do not ask what you can settle yourself" is bounded by the going-ahead rule
    and says in so many words that a held call is the operator's, so the narrowing
    cannot be read as leave to act on a thing the gate would have asked about.
    """
    paragraph = _told("\n".join(templates._asking_lines()))
    assert "within the going-ahead rule" in paragraph
    assert "a call it holds is the operator's to approve" in paragraph
    for withheld in ("never ask", "do not ask the operator", "without asking"):
        assert withheld not in paragraph.lower()
        assert withheld not in _skill().lower()


def test_unattended_text_does_not_send_a_conversation_to_raise_decision() -> None:
    """
    The two sentences that pointed two ways: an autonomous session is told to ask
    in its reply when the operator writes, and to raise everything else, which
    made a raise the answer to a conversation. The raise carries the exception.
    A session with no operator attached has no conversation to be told of.
    """
    autonomous = _told("\n".join(templates._unattended_rule_lines(Policy.AUTONOMOUS)))
    assert "is asked at once with raise_decision unless the operator is in the conversation" in (
        autonomous
    )
    assert (
        "when the operator writes to you, scope and priority are theirs, so ask in your reply"
        in (autonomous)
    )
    for policy in (Policy.STRICT, Policy.PERMISSIVE):
        told = _told("\n".join(templates._unattended_rule_lines(policy)))
        assert "unless the operator is in the conversation" not in told


def test_a_lead_is_told_the_digest_counts_what_waits_and_describes_none_of_it() -> None:
    told = _told(lead_briefing(FEATURE, Policy.STRICT))
    assert "what is waiting on them" not in told
    for said in (
        "What waits on the operator it counts and does not describe",
        "the open question pinned above their input",
        "so a report names no question's text and does not re-list what is open",
    ):
        assert said in told, said


def test_a_lead_is_told_when_the_raise_is_not_the_channel() -> None:
    told = _told(lead_briefing(FEATURE, Policy.STRICT))
    for said in (
        "when nobody is in the conversation or the ask must outlive it",
        "while the operator is writing to you ask in your reply instead",
    ):
        assert said in told, said


@pytest.mark.parametrize("raiser", ["lead", "worker"])
def test_whoever_raises_is_told_one_at_a_time_and_in_the_operators_terms(raiser: str) -> None:
    prompt = (
        lead_briefing(FEATURE, Policy.STRICT)
        if raiser == "lead"
        else worker_prompt(Role(name="w", description="d", prompt="p"))
    )
    told = _told(prompt)
    for said in (
        "The operator answers one question at a time, with a count of those behind it",
        "raise the next only when the open one is answered or withdrawn",
        "not what you can settle yourself within what you are allowed to settle",
        "ids and internal names belong in sources and in the evidence at the end of body",
    ):
        assert said in told, said


def test_a_worker_has_no_conversation_to_ask_in_and_is_not_told_to() -> None:
    told = _told(worker_prompt(Role(name="w", description="d", prompt="p")))
    assert "ask in your reply" not in told
    assert "## Asking the operator" not in told


def test_raise_decision_says_when_it_is_the_channel_and_carries_an_example() -> None:
    told = _told(_tool("raise_decision").description)
    for said in (
        "when nobody is in the conversation or the ask must outlive it",
        "While the operator is writing to you, ask in your reply instead",
        "do not ask what you can settle yourself",
        "one question at a time, pinned above their input with a count of those behind it",
        "raise the next only when the open one is answered or withdrawn",
        "write for them in their terms with ids and internal names kept to the evidence",
        "Every problem with a call is reported in one refusal",
        "Example: question",
        f"body is at most {model.MAX_DECISION_BODY_CHARS} characters",
        f"question {model.MAX_DECISION_QUESTION_CHARS}",
    ):
        assert said in told, said


def test_the_raise_decision_example_is_a_call_that_is_not_refused() -> None:
    """
    An example that the tool itself refuses would teach the refusal. The call in
    the description is read out of it and raised through the server and the
    handler, so a field the handler requires and the example leaves out fails here.
    """
    from pptmstr.store import Store
    from tests.test_bus import DEV, _live_bus, _team

    described = _tool("raise_decision").description
    found = re.search(
        r'Example: question "([^"]*)", body "([^"]*)", standing "(\w+)", '
        r'if_unanswered "([^"]*)", options (\[[^\]]*\])\.',
        " ".join(described.split()),
    )
    assert found is not None, described
    question, body, standing, if_unanswered, options = found.groups()
    args = {
        "question": question,
        "body": body,
        "standing": standing,
        "if_unanswered": if_unanswered,
        "options": json.loads(options),
    }
    assert set(bus.RAISE_DECISION_REQUIRED) <= set(args)
    store = Store()
    _team(store)
    with _live_bus() as live:
        said = live.call(store, "raise_decision", args, sender=DEV)

    assert not said.startswith("The decision was NOT raised."), said
    (made,) = store.snapshot().decisions.values()
    assert (made.question, made.body, made.if_unanswered) == (question, body, if_unanswered)
    assert [option.choice for option in made.options] == ["Merge now", "Wait"]


def test_send_to_peer_states_its_limits_and_carries_an_example() -> None:
    spec = _tool("send_to_peer")
    props = spec.schema["properties"]
    assert str(bus.MAX_LINE_CHARS) in props["subject"]["description"]
    assert str(bus.MAX_TEXT_CHARS) in props["body"]["description"]
    assert "not message" in props["body"]["description"]
    told = _told(spec.description)
    assert "Every problem with a call is reported in one refusal" in told
    assert "Example: channel" in told
    assert 'subject "Branch is ready to merge"' in told


def test_send_to_peer_reports_every_problem_in_one_refusal() -> None:
    refused = bus._stated_peer_message(
        {
            "channel": "",
            "subject": "s" * (bus.MAX_LINE_CHARS + 1),
            "body": "b" * (bus.MAX_TEXT_CHARS + 1),
            "needs_answer": "maybe",
            "re": "not-an-id",
            "incident": False,
        }
    )
    assert isinstance(refused, str)
    for said in (
        "send_to_peer takes no incident",
        "channel is the name of a link",
        "needs_answer is 'maybe'",
        "re is not a message id",
        "subject is",
        "body is",
    ):
        assert said in refused, said


def test_send_to_peer_with_one_problem_says_just_that_one() -> None:
    refused = bus._stated_peer_message(
        {"channel": "api-team", "subject": "s", "body": "b", "re": 7}
    )
    assert refused == "re is not text. It is a message id: give it as a string, or omit it."


def test_send_to_peer_with_no_problem_is_the_message_stated() -> None:
    stated = bus._stated_peer_message(
        {"channel": "api-team", "subject": " s ", "body": "b", "needs_answer": True}
    )
    assert not isinstance(stated, str)
    assert (stated.channel, stated.subject, stated.body, stated.needs_answer) == (
        "api-team",
        "s",
        "b",
        True,
    )
