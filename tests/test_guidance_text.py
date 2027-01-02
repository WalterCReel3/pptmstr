"""
What agents are told about spending the operator's attention
(planning/2027-01-01-every-operator-question-is-a-decision.md, which supersedes
the asking-in-the-reply part of
planning/2026-12-03-the-operator-keeps-one-question-in-view.md, "Built by
`guidance`"): every question goes through ``raise_decision``, one at a time, in
the operator's terms, and stays in front of them until it is answered. The text
lives in three places, the going-ahead skill, the role text and two tool descriptions, and each
is held to the same clauses here.

Every clause is a behaviour that is built: a raised decision is listed in OPEN WITH YOU
until it is answered, dismissed or withdrawn, is read and answered in DETAIL, and is
counted on SESSION's line under the log (``ui.attention_banner``) where a session is
under the cursor, and ``raise_decision`` takes one Markdown body. The guidance never
tells an agent to withhold what its gate asks.
"""

from __future__ import annotations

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
    "Every question to the operator goes through raise_decision, "
    "whether or not they are in the conversation",
    "Ask one question at a time",
    "ids and internal names kept to the evidence",
    "not what you can settle yourself within the going-ahead rule",
    "does not repeat it",
    "answer in one line, not a recap",
    "None of this narrows what your gate asks",
)


def test_the_skill_says_where_to_ask_and_how_much() -> None:
    told = _skill()
    for said in (
        "is asked at once, by the session whose work waits, and never left as a sentence in a file",
        "a step your sandbox denies is a command you ask them to run with request_command "
        "where your session has it",
        "a question is asked with raise_decision, "
        "whether or not the operator is in the conversation",
        "The operator's attention is the scarce thing",
        "a question is not done until it is answered",
        "Ask one at a time",
        "ids and internal names kept to the evidence",
        "never what you can settle yourself under the rule above",
        "A raised decision stays in front of the operator until answered, so no report repeats it",
        "gets one line, not a recap",
    ):
        assert said in told, said
    assert "otherwise with raise_decision" not in told
    assert "every other question" not in told
    for removed in ("ask in your reply", "in your reply while the operator", "re-list no queue"):
        assert removed not in told, removed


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
    for removed in ("Open with you", "ask in your reply", "nobody is in the conversation"):
        assert removed not in paragraph, removed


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


def test_unattended_text_sends_a_conversation_to_raise_decision_too() -> None:
    """
    An autonomous session is told that the operator may still write, that scope
    and priority are then theirs, and that a question it has for them still
    goes through a raise: the two sentences agree and neither carves out the conversation.
    A session with no operator attached has no conversation to be told of.
    """
    autonomous = _told("\n".join(templates._unattended_rule_lines(Policy.AUTONOMOUS)))
    assert "is asked at once with raise_decision, and the work" in autonomous
    assert (
        "when the operator writes to you, scope and priority are theirs, "
        "and a question you have for them goes through raise_decision "
        "even while they are writing to you"
    ) in autonomous
    assert "ask in your reply" not in autonomous
    assert "unless the operator is in the conversation" not in autonomous
    for policy in (Policy.STRICT, Policy.PERMISSIVE):
        told = _told("\n".join(templates._unattended_rule_lines(policy)))
        assert "scope and priority are theirs" not in told
        assert "writing to you" not in told


def test_a_lead_is_told_the_digest_counts_what_waits_and_describes_none_of_it() -> None:
    told = _told(lead_briefing(FEATURE, Policy.STRICT))
    assert "what is waiting on them" not in told
    for said in (
        "What waits on the operator it counts and does not describe",
        "a raised question stays there until it is answered",
        "so a report names no question's text and does not re-list what is open",
    ):
        assert said in told, said


def test_a_lead_is_told_the_raise_is_the_channel_in_a_conversation_too() -> None:
    told = _told(lead_briefing(FEATURE, Policy.STRICT))
    assert "whether or not they are in the conversation" in told
    for removed in (
        "when nobody is in the conversation or the ask must outlive it",
        "ask in your reply",
        "Open with you",
    ):
        assert removed not in told, removed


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


def test_raise_decision_is_the_channel_for_every_operator_question_and_carries_an_example() -> None:
    told = _told(_tool("raise_decision").description)
    for said in (
        "whether or not the operator is in the conversation",
        "do not ask what you can settle yourself",
        "one question at a time, with a count of those behind it",
        "raise the next only when the open one is answered or withdrawn",
        "write for them in their terms with ids and internal names kept to the evidence",
        "Every problem with a call is reported in one refusal",
        "Example: question",
        f"body is at most {model.MAX_DECISION_BODY_CHARS} characters",
        f"question {model.MAX_DECISION_QUESTION_CHARS}",
    ):
        assert said in told, said
    assert "ask in your reply instead" not in told


def test_the_raise_decision_example_is_a_call_that_is_not_refused() -> None:
    """
    An example that the tool itself refuses would teach the refusal. The one in
    the description is checked against the handler's own shape checks.
    """
    example = _told(_tool("raise_decision").description).split("Example: ", 1)[1]
    assert 'standing "operators"' in example
    assert 'options ["Merge now", "Wait"]' in example
    question = example.split('question "', 1)[1].split('"', 1)[0]
    body = example.split('body "', 1)[1].split('", standing', 1)[0]
    assert len(question) <= model.MAX_DECISION_QUESTION_CHARS and "\n" not in question
    assert len(body) <= model.MAX_DECISION_BODY_CHARS
    for label in ("Merge now", "Wait"):
        assert len(label) <= model.MAX_DECISION_LABEL_CHARS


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
