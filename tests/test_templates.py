"""
Work templates: the team shape, and the briefing generated from it.

Templates are configuration, so these are ordinary data tests -- no SDK, no
threads. The properties worth pinning are the ones that fail silently: a briefing
that names a role the SDK was never given, a worker that cannot be reached because
its tool list omitted the bus, and a default that quietly stops being solo.
"""

from __future__ import annotations

import inspect
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from pptmstr import grant, templates
from pptmstr.gate.policy import Policy
from pptmstr.templates import (
    BUS_TOOL_NAMES,
    COMMAND_HEADING,
    COMMAND_TOOL_NAMES,
    FEATURE,
    LINK_RULES,
    RESEARCH,
    SOLO,
    Role,
    WorkTemplate,
    lead_briefing,
    worker_prompt,
)


def test_solo_is_first_so_teams_are_opt_in() -> None:
    # The launcher's default is index 0. If this order changes, every launch that
    # does not touch the combo silently becomes a team.
    assert templates.names()[0] == "solo"
    assert templates.BUILT_IN[0] is SOLO


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_an_attended_solo_session_briefs_the_going_ahead_paragraph_and_its_command_section(
    policy: Policy, contained: bool
) -> None:
    """
    The operator, answering dq-56a9f1f7f574 (whether an ordinary solo session is
    told to load the going-ahead skill too): "Let's just be consistent. Meaning
    they all get the same brief." So an ordinary solo session gets the paragraph
    every lead gets, and S18's solo rule otherwise stands: no team, no board, no
    job, no asking section. It reads how to ask for a session on
    request_session's own description.

    brief-solo-env2: a contained session holds ``request_command`` whatever its
    team (``bus.offered_tools``), so it is told how to use it in the words a team
    is; an uncontained one's briefing is the paragraph alone, as before.
    """
    assert lead_briefing(SOLO, policy, contained) == "\n".join(
        [
            *templates._going_ahead_lines(contained),
            *templates._asking_lines(),
            *templates._command_lines(contained),
        ]
    )


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize(
    ("policy", "interactive"),
    [(Policy.AUTONOMOUS, True), (Policy.AUTONOMOUS, False)]
    + [(policy, False) for policy in (Policy.STRICT, Policy.PERMISSIVE)],
)
def test_an_unattended_solo_session_briefs_the_paragraph_then_the_unattended_rules(
    policy: Policy, interactive: bool, contained: bool
) -> None:
    """
    brief-by-mode: dq-56a9f1f7f574's "they all get the same brief", and its "I
    wonder if this is more about autonomy rather than team structure". A solo
    session nobody answers is told what every unattended team is told about
    acting without the operator, and nothing about a team it does not have.
    brief-solo-env2 adds the capacity paragraph and the command section, in the
    order a team reads them.
    """
    assert (
        lead_briefing(SOLO, policy, contained, interactive=interactive)
        == "\n".join(
            [
                *templates._going_ahead_lines(contained),
                *templates._asking_lines(),
                *templates._unattended_rule_lines(policy),
                *templates._unattended_environment_lines(policy, contained),
                *templates._capacity_lines(policy, spawns=True),
                *templates._command_lines(contained),
            ]
        ).strip()
    )


_SANDBOX_PARAGRAPH = "Writes outside the directory this session was launched in are denied"
_MEMORY_SAID = "auto memory is off for this session and is not yours to write"

# Every unattended pair of policy and interactive, as ``_UNATTENDED_CASES`` below.
_UNATTENDED_CASES_SOLO = [
    (Policy.AUTONOMOUS, True),
    (Policy.AUTONOMOUS, False),
    (Policy.STRICT, False),
    (Policy.PERMISSIVE, False),
]


@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize(("policy", "interactive"), _UNATTENDED_CASES_SOLO)
def test_an_unattended_solo_session_is_told_its_sandbox_and_that_memory_is_off(
    policy: Policy, interactive: bool, contained: bool, from_request: bool
) -> None:
    """
    brief-solo-env. ``driver._environment`` turns auto memory off on
    ``runs_unattended`` whatever the team, and the sandbox bounds an
    ``AUTONOMOUS`` session by its level and not by its team, so a solo session
    is told both, once each, as a team lead is. The sandbox paragraph stays
    ``AUTONOMOUS``'s: nothing sandboxes a headless STRICT or PERMISSIVE session.
    """
    flat = _flat(
        lead_briefing(SOLO, policy, contained, from_request=from_request, interactive=interactive)
    )
    assert flat.count(_MEMORY_SAID) == 1
    assert flat.count(_SANDBOX_PARAGRAPH) == (1 if policy is Policy.AUTONOMOUS else 0)
    if policy is Policy.AUTONOMOUS:
        assert templates.SANDBOX_WORKTREE_WRITES in flat


@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
def test_an_unattended_solo_session_is_sent_to_the_command_section_for_a_denied_step(
    contained: bool, from_request: bool
) -> None:
    """
    brief-solo-env2: a contained solo session is briefed the command section a
    team is, so its sandbox paragraph sends a denied step to "the next section"
    as a team's does, and that section is the next one. One that is not
    contained is told to record the step as blocked and is not told of a tool
    it lacks.
    """
    briefing = lead_briefing(SOLO, Policy.AUTONOMOUS, contained, from_request=from_request)
    flat = _told(briefing)
    if contained:
        assert flat.count("the next section says how") == 1
        after = briefing.split("the next", 1)[1]
        assert after.split("\n## ", 1)[1].startswith(COMMAND_HEADING.removeprefix("## "))
    else:
        assert "the next section says how" not in flat
        assert "a step to record as blocked, naming what it needed" in flat
        assert "request_command" not in flat
    assert "a step to ask the operator to run with request_command" not in flat


_SOLO_CASES = [(Policy.STRICT, True), (Policy.PERMISSIVE, True), *_UNATTENDED_CASES_SOLO]


@pytest.mark.parametrize("granted", [False, True])
@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize(("policy", "interactive"), _SOLO_CASES)
def test_a_contained_solo_session_is_told_how_to_ask_for_a_command_once(
    policy: Policy, interactive: bool, contained: bool, from_request: bool, granted: bool
) -> None:
    """
    brief-solo-env2. ``bus.offered_tools`` gives ``request_command`` to every
    contained session, solo or team, attended or not, and ``run_granted`` to one
    with grants armed; a tool held and never explained is learnt from its
    description alone. So every contained solo briefing carries the command
    section once, and the granted block once where there are grants. An
    uncontained one names neither tool.
    """
    grants = _granted() if granted else ()
    briefing = lead_briefing(
        SOLO, policy, contained, grants, from_request=from_request, interactive=interactive
    )
    told = _told(briefing)
    if contained:
        assert briefing.count(COMMAND_HEADING) == 1
        assert told.count("Ask, then carry on.") == 1
        assert briefing.count(templates.GRANTED_HEADING) == (1 if granted else 0)
        assert ("run_granted" in told) is granted
    else:
        assert COMMAND_HEADING not in briefing
        assert templates.GRANTED_HEADING not in briefing
        assert "request_command" not in told
        assert "run_granted" not in told


@pytest.mark.parametrize("granted", [False, True])
def test_the_command_section_a_solo_session_reads_names_no_team(granted: bool) -> None:
    """
    The section is one text for every session, so the words a solo session reads
    there must not send it to workers, a board or a lead it does not have.
    """
    grants = _granted() if granted else ()
    for policy, interactive in _SOLO_CASES:
        section = _told(
            _command_block(lead_briefing(SOLO, policy, True, grants, interactive=interactive))
        )
        lowered = section.lower()
        for word in ("worker", "claim_task", "board", "team", "the lead", "complete_task"):
            assert word not in lowered, (policy, interactive, word)


_CAPACITY_SAID = "an answer about capacity rather than about the call"


@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("cap", [None, 0, 1, 8])
@pytest.mark.parametrize(("policy", "interactive"), _SOLO_CASES)
def test_a_solo_session_under_a_cap_is_told_a_refused_spawn_is_about_capacity_once(
    policy: Policy, interactive: bool, cap: int | None, contained: bool, from_request: bool
) -> None:
    """
    brief-solo-env2. The driver holds every session's ``Agent`` calls to
    ``subagent_cap`` (``AgentSession._gate_tool_use``'s at-cap deny, ahead of
    ``classify``), solo or team, so the paragraph a team reads is a solo
    session's too. Its keying is otherwise the team's: ``AUTONOMOUS`` alone,
    since a STRICT or PERMISSIVE session's spawns go to the gate, and never at
    cap 0, where no refused spawn later succeeds.
    """
    flat = _flat(
        lead_briefing(
            SOLO,
            policy,
            contained,
            from_request=from_request,
            subagent_cap=cap,
            interactive=interactive,
        )
    )
    expected = 1 if policy is Policy.AUTONOMOUS and cap != 0 else 0
    assert flat.count(_CAPACITY_SAID) == expected
    assert "depends_on" not in flat
    for word in ("worker", "claim_task", "board"):
        assert word not in "\n".join(templates._capacity_lines(policy, spawns=True)).lower()


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize(("policy", "interactive"), _UNATTENDED_CASES_SOLO)
def test_the_memory_paragraph_is_true_of_a_session_that_holds_no_link(
    policy: Policy, interactive: bool, contained: bool
) -> None:
    """
    Every session is offered the peer tools (``bus.offered_tools``), so a solo
    lead can be linked, but most hold no link and a worker never does: links
    join leads. The paragraph offers the link only on that condition, rather
    than asserting this session holds one.
    """
    for who, prompt in _every_prompt(policy, contained, interactive):
        flat = _flat(prompt)
        assert flat.count(_MEMORY_SAID) == 1, who
        assert "if you hold a link to another session, send it over that link" in flat, who
        assert "a link this session holds" not in flat, who


@pytest.mark.parametrize(
    ("policy", "interactive", "unattended"),
    [
        (Policy.STRICT, True, False),
        (Policy.PERMISSIVE, True, False),
        (Policy.AUTONOMOUS, True, True),
        (Policy.STRICT, False, True),
        (Policy.PERMISSIVE, False, True),
        (Policy.AUTONOMOUS, False, True),
    ],
)
def test_runs_unattended_is_autonomous_or_nobody_attached(
    policy: Policy, interactive: bool, unattended: bool
) -> None:
    """
    The one definition the briefing and the driver's gate both read
    (``driver.AgentSession._unattended``), so a session the gate answers for
    nobody is a session told so.
    """
    assert templates.runs_unattended(policy, interactive) is unattended


# Every briefing kind there is: an ordinary and a requested solo lead, and a
# team lead and its workers, requested or not.
def _every_prompt(policy: Policy, contained: bool, interactive: bool) -> list[tuple[str, str]]:
    prompts = []
    for template in (SOLO, FEATURE, RESEARCH):
        for from_request in (False, True):
            prompts.append(
                (
                    f"{template.name} lead from_request={from_request}",
                    lead_briefing(
                        template,
                        policy,
                        contained,
                        from_request=from_request,
                        interactive=interactive,
                    ),
                )
            )
        for role in template.roles:
            prompts.append(
                (
                    f"{template.name} {role.name}",
                    worker_prompt(role, "/briefs/s1", policy, contained, interactive=interactive),
                )
            )
    return prompts


_UNATTENDED_CASES = [(Policy.AUTONOMOUS, True), (Policy.AUTONOMOUS, False)] + [
    (policy, False) for policy in (Policy.STRICT, Policy.PERMISSIVE)
]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize(("policy", "interactive"), _UNATTENDED_CASES)
def test_every_unattended_session_reads_the_same_rules_exactly_once(
    policy: Policy, interactive: bool, contained: bool
) -> None:
    """
    brief-by-mode, the operator on dq-56a9f1f7f574: "they all get the same
    brief". What an unattended session is told about acting without the
    operator is one text, byte for byte, solo or team, lead or worker. The
    clauses it bounds settling by are in it, so a solo session gets them too.
    """
    rules = "\n".join(templates._unattended_rule_lines(policy)).strip()
    told = _told(rules)
    for said in (
        "What is yours to settle is how to do work that is already approved",
        "inside your worktree, in a way that can be undone",
        "Anything else, new behaviour above all, is asked at once with raise_decision",
        "what you write in if_unanswered is then what happens",
        _OPERATOR_ONLY_DEFAULT,
        "Unattended means nobody answers this session's decision and command rows",
        f"is the {templates.GOING_AHEAD_SKILL} skill's rule",
    ):
        assert said in told, said
    for who, prompt in _every_prompt(policy, contained, interactive):
        assert prompt.count(rules) == 1, who
        assert prompt.count(_UNATTENDED_HEADING) == 1, who


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize(("policy", "interactive"), _UNATTENDED_CASES)
def test_an_unattended_solo_session_is_told_nothing_about_a_team(
    policy: Policy, interactive: bool, contained: bool
) -> None:
    """
    A solo session has no workers, board or claims, and a briefing that names
    them sends it looking for tools it was never given. The whole of an
    ordinary solo briefing is checked; a requested one's request and practice
    sections are their own, so there it is the rules it shares with a team.
    """
    for told in (
        lead_briefing(SOLO, policy, contained, interactive=interactive),
        "\n".join(templates._unattended_rule_lines(policy)),
    ):
        lowered = _told(told).lower()
        for word in ("worker", "claim_task", "board", "team", "the lead"):
            assert word not in lowered, word


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_a_headless_session_is_not_told_its_mode_was_chosen_or_sandboxed(
    policy: Policy, contained: bool
) -> None:
    """
    With no operator attached the gate denies rather than parks ("no operator is
    attached"), and nothing sandboxes a STRICT or PERMISSIVE session. What only
    AUTONOMOUS makes true -- that nobody watching is the operator's choice, that
    the operator may still write in the conversation, the sandbox's shape, the
    cap as the one volume control -- is not said to it.
    """
    for who, prompt in _every_prompt(policy, contained, interactive=False):
        flat = _flat(prompt)
        assert _UNATTENDED_HEADING in prompt, who
        for absent in (
            "a choice the operator made rather than an accident",
            "It does not mean nobody is in the conversation",
            "Writes outside the directory this session was launched in are denied",
            "an answer about capacity rather than about the call",
        ):
            assert absent not in flat, (who, absent)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_requested_solo_lead_is_briefed_on_its_check_in_and_nothing_else(
    policy: Policy, contained: bool
) -> None:
    """
    A request's default template is solo, and S18's check-in has no other way
    to reach a requested solo lead: it is told that, that it cannot ask, and
    what to check before it promises, relays or asks, and when to load the
    going-ahead skill (skill-ahead), and, unattended, the rules every unattended
    session reads (brief-by-mode), and nothing a team lead is told about its
    team, board or job.
    """
    briefing = lead_briefing(SOLO, policy, contained, from_request=True)
    assert (
        briefing
        == "\n".join(
            [
                *templates._session_request_lines(policy, True, contained),
                *templates._practice_lines(contained),
                "",
                *templates._going_ahead_lines(contained),
                *templates._asking_lines(),
                *(
                    [
                        *templates._unattended_rule_lines(policy),
                        *templates._unattended_environment_lines(policy, contained),
                        *templates._capacity_lines(policy, spawns=True),
                    ]
                    if policy is Policy.AUTONOMOUS
                    else []
                ),
                *templates._command_lines(contained),
            ]
        ).strip()
    )
    assert briefing.startswith(templates.REQUESTED_SESSION_HEADING)
    for absent in (
        templates.SESSION_REQUEST_HEADING,
        "## Your team",
        "## Linked sessions",
        "## Your job",
        "declare_task",
    ):
        assert absent not in briefing, absent


def test_every_built_in_has_a_unique_name() -> None:
    names = templates.names()
    assert len(set(names)) == len(names)


def test_role_names_are_lowercase_because_they_are_addresses() -> None:
    """
    A role name is what the model writes in post_concern(to=...), and
    AgentSession.resolve_role lowercases its argument. Two roles differing only in
    case would be one address, and the second would be unreachable.
    """
    for template in templates.BUILT_IN:
        for role in template.roles:
            assert role.name == role.name.lower(), f"{template.name}:{role.name}"


def test_lookup_is_case_insensitive_and_trimmed() -> None:
    assert FEATURE.role("  BUILDER ") is not None
    assert templates.by_name("  FEATURE  ") is FEATURE
    assert templates.by_name("nope") is None


# -- the briefing -----------------------------------------------------------------


def test_the_briefing_names_exactly_the_roles_that_exist() -> None:
    """
    Generated rather than written out, so the prose cannot drift from the roles
    actually handed to the SDK. A briefing naming a teammate that does not exist
    costs the lead turns discovering it cannot be reached.
    """
    for template in templates.BUILT_IN:
        briefing = lead_briefing(template)
        for role in template.roles:
            assert f"**{role.name}**" in briefing
        for other in templates.BUILT_IN:
            for role in other.roles:
                if template.role(role.name) is None:
                    assert f"**{role.name}**" not in briefing


def test_the_briefing_tells_the_lead_to_wait() -> None:
    # The failure mode a lead prompt exists to prevent: a lead that implements the
    # work itself while a worker is doing the same thing.
    briefing = lead_briefing(FEATURE)
    assert "wait" in briefing.lower()
    assert "do not implement" in briefing.lower()


# -- the count nouns the briefing is allowed to use -------------------------------
#
# The rewrite that removed "one agent per role" was argued from an **absence**: the
# retired briefing contained no "several", no "more than one", nothing plural
# applied to a role, so the singular was the whole instruction the lead had. Prose
# is additive, so an assertion that the new wording is present cannot keep the old
# one out -- a sentence appended to the fan-out paragraph, or to `## Your job`,
# restores "start one of each and wait" with every presence assertion still green.
#
# So this is an allowlist over count nouns rather than a blocklist of phrasings.
# Every clause of the generated body that puts a number on something has to be one
# of the ones below; anything else is by construction a statement about how many
# agents something gets, which is the class of instruction being excluded. Adding
# an entry here is a decision about fan-out, not a formatting fix.

_COUNT_WORD = re.compile(r"\b(one|two|single|only|exactly)\b")

_ALLOWED_COUNTS = (
    # A role is not an agent, and the fan-out is tied to the board's shape rather
    # than to the roster's length.
    "not a single agent",
    "one worker per independent task",
    "one per independent task, not one per role",
    "rather than one after another",
    # A worker's own throughput, stated on the tool that makes it true.
    "unblocked item, one at a time",
    # The bound on parallelism that is real: two writers, one file.
    "two tasks with no dependency",
    "two agents on work",
    "two agents editing the same file",
    "when two tasks on your board would write the same file",
    # Final checks are counted per worktree, not per role.
    "there is one check per worktree",
    # The sandbox's refusal quoted as it reads, which counts nothing.
    "read-only file system",
    # When an operator-only question is asked, which counts nothing.
    "is asked at once with",
    # How many questions the operator is asked at a time and how long an answer to a
    # status nudge is: they count questions and lines, and say nothing of agents.
    "one question at a time",
    "in one line",
    # The gate's one command for the operator, which counts a command and no agent.
    "final gate includes one reviewed `request_command`",
)


def _counted_clauses(text: str) -> list[str]:
    """Every clause of ``text`` that puts a number on something, whitespace flattened."""
    flat = " ".join(text.split())
    return [c.strip() for c in re.split(r"[.;—]", flat) if _COUNT_WORD.search(c.lower())]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_is_not_told_to_drain_a_parallelisable_board_through_one_worker(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    The hazard is a lead that declares four independent tasks, starts one agent of
    each role, and then waits while a single worker claims them in turn. Every
    count noun in this briefing is what decides that: a role has to read as a job
    description that several agents can hold, and the fan-out has to be tied to the
    number of independent tasks rather than to the number of roles.

    No number is stated on purpose. A figure in the prose is a figure that
    disagrees with whatever ceiling the operator is actually running under.

    Run over every policy, because the allowlist is over the generated body and
    each policy generates a different one. The unattended text talks about a cap
    on how many agents run at once, which is exactly the subject matter this
    excludes -- it is allowed to say what the cap is and not allowed to turn that
    into an instruction about fan-out. A contained session's briefing is a
    different body again, with the command tools in it.
    """
    briefing = lead_briefing(template, policy, contained)
    assert "several agents in the same role" in briefing
    assert "one per independent task, not one per role" in briefing
    assert "independent" in briefing

    # And nothing anywhere below the roster caps a role at one agent. Scoped from
    # this heading because a lead_prompt above it is the template's own words --
    # RESEARCH's asks for "one answer" -- while everything after it is generated
    # here and is the text this rewrite owns.
    body = briefing.split("## How the team coordinates", 1)[1]
    for clause in _counted_clauses(body):
        assert any(ok in clause.lower() for ok in _ALLOWED_COUNTS), clause

    # The one retired phrasing with no number in it. "Them" is the roster, and a
    # roster instantiated once is exactly the reading being removed.
    assert "start them in this order" not in briefing.lower()


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_the_briefing_gives_the_address_of_the_second_agent_in_a_role(
    template: WorkTemplate,
) -> None:
    """
    Fan-out without this line produces agents the lead cannot answer. A role's bus
    address is instance-keyed -- the first agent holds the bare name and later ones
    take a suffix -- and nothing else in the session tells the lead that, so a
    concern meant for the second builder goes to the first.

    The worked example is generated from a role this template has, for the same
    reason the roster is: a hardcoded `builder-2` would name a teammate the
    research team does not have.
    """
    example = template.roles[0].name
    briefing = lead_briefing(template)
    assert f"`{example}-2`" in briefing
    for other in templates.BUILT_IN:
        for role in other.roles:
            if template.role(role.name) is None:
                assert f"{role.name}-2" not in briefing


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_running_several_agents_does_not_licence_two_writers_on_one_file(
    template: WorkTemplate,
) -> None:
    """
    Parallelism is granted across *independent* tasks only. `depends_on` is the
    mechanism that makes a task independent, so the briefing has to name it where
    it tells the lead to fan out -- otherwise "one worker per task" reads as
    permission to put two agents on the same file.
    """
    job = lead_briefing(template).split("## Your job", 1)[1]
    assert "two agents editing the same file" in job
    assert "`depends_on`" in job
    assert "**wait**" in job


# The only count a description may carry. A description is one line of the lead's
# roster, so a number in it is read as a number of agents no matter what it was
# written about -- "Run exactly one builder" and "Give it one task at a time" both
# land there as a ceiling. This one is a fact about the worker's own claimed work
# and says so grammatically: the subject is the worker, not the lead.
_ALLOWED_COUNTS_IN_A_DESCRIPTION = ("works one claimed task at a time",)


def test_a_role_description_bounds_the_worker_not_the_leads_fan_out() -> None:
    """
    A description is rendered into the lead's roster, so it is read as an
    instruction to the lead. "Give it one task at a time" is true of the worker --
    `claim_task()` returns a single item -- and false as a cap on how many agents
    the role may run, which is what the lead sees. The throughput claim belongs on
    the tool that makes it true.

    Checked as an absence over every count noun rather than as a blocklist of the
    phrasing that was there before: the roster is generated, so any description can
    put a ceiling in the briefing, and the ceiling does not have to be spelled the
    way the retired one was.
    """
    for template in templates.BUILT_IN:
        for role in template.roles:
            where = f"{template.name}:{role.name}"
            for clause in _counted_clauses(role.description):
                assert any(
                    ok in clause.lower() for ok in _ALLOWED_COUNTS_IN_A_DESCRIPTION
                ), f"{where}: {clause}"
            # The retired phrasing itself, named because it is what was there.
            assert "give it" not in role.description.lower(), where
    assert "take the oldest unblocked item, one at a" in lead_briefing(FEATURE)


def test_the_briefing_carries_the_spawn_order_when_there_is_one() -> None:
    assert "reviewer → builder" in lead_briefing(FEATURE)


def test_a_template_without_a_spawn_order_says_nothing_about_one() -> None:
    plain = WorkTemplate(
        name="plain",
        description="d",
        lead_prompt="p",
        roles=(Role(name="w", description="d", prompt="p"),),
    )
    assert "→" not in lead_briefing(plain)


def test_ordered_roles_puts_listed_ones_first_and_keeps_the_rest() -> None:
    template = WorkTemplate(
        name="t",
        description="d",
        lead_prompt="p",
        roles=(
            Role(name="a", description="d", prompt="p"),
            Role(name="b", description="d", prompt="p"),
            Role(name="c", description="d", prompt="p"),
        ),
        spawn_order=("c", "a"),
    )
    # Nothing is dropped by being unlisted. A role missing from the briefing is a
    # role the lead never starts.
    assert [r.name for r in template.ordered_roles()] == ["c", "a", "b"]


def test_an_unknown_name_in_the_spawn_order_is_skipped_not_fatal() -> None:
    template = WorkTemplate(
        name="t",
        description="d",
        lead_prompt="p",
        roles=(Role(name="a", description="d", prompt="p"),),
        spawn_order=("typo", "a"),
    )
    assert [r.name for r in template.ordered_roles()] == ["a"]


# -- tools ------------------------------------------------------------------------


def test_a_restricted_role_still_gets_the_bus() -> None:
    """
    The bus is how a worker is a teammate rather than a sub-agent running nearby.
    A restricted role that lost it would look like a hung agent -- reachable in the
    lead's mental model, silent in fact -- so tool_list adds it rather than trusting
    whoever wrote the role.
    """
    role = Role(name="r", description="d", prompt="p", tools=("Read",))
    tools = role.tool_list()
    assert tools is not None
    assert set(BUS_TOOL_NAMES) <= set(tools)
    assert "Read" in tools


def test_an_unrestricted_role_inherits_everything() -> None:
    # None means "inherit", and adding the bus names here would turn an inherit
    # into a restriction that silently drops Edit and Bash.
    assert Role(name="r", description="d", prompt="p").tool_list() is None


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_review_roles_cannot_edit(template: WorkTemplate) -> None:
    """
    A reviewer that can quietly fix what it was asked to find stops reporting.
    These roles are read-only on purpose, and the restriction is the feature.
    """
    for role in template.roles:
        if role.name in ("reviewer", "skeptic"):
            tools = role.tool_list()
            assert tools is not None
            assert not {"Edit", "Write", "MultiEdit", "Bash"} & set(tools), role.name


def test_the_bus_names_in_templates_match_the_bus() -> None:
    # templates.py is SDK-free and spells the tool names rather than importing
    # them from bus.py, which is not. This keeps the two copies honest.
    from pptmstr.bus import BUS_TOOLS, COMMAND_TOOLS, PEER_TOOLS

    assert set(BUS_TOOL_NAMES) == set(BUS_TOOLS)
    # A worker's list never carries the tools between leads: only a lead sends
    # to another team, and the handler refuses anyone else.
    assert not set(PEER_TOOLS) & set(BUS_TOOL_NAMES)
    assert set(COMMAND_TOOL_NAMES) == set(COMMAND_TOOLS)
    assert not set(COMMAND_TOOL_NAMES) & set(BUS_TOOL_NAMES)


def test_a_restricted_role_has_the_command_tools_where_the_session_has_them() -> None:
    """
    The command tools are on a contained session's server and no other, so a
    restricted role is given their names there and nowhere else. Without them a
    role would be briefed on a tool its tool list leaves out; with them on an
    uncontained session it would be listed a tool that does not exist.
    """
    role = Role(name="r", description="d", prompt="p", tools=("Read",))
    without, with_ = role.tool_list(), role.tool_list(contained=True)

    assert without is not None and with_ is not None
    assert without == role.tool_list(contained=False)
    assert not set(COMMAND_TOOL_NAMES) & set(without)
    assert with_ == [*without, *COMMAND_TOOL_NAMES]
    assert Role(name="r", description="d", prompt="p").tool_list(contained=True) is None


# -- worker prompts ---------------------------------------------------------------


def test_a_worker_is_told_to_read_its_inbox_and_claim_work() -> None:
    prompt = worker_prompt(Role(name="w", description="d", prompt="You build things."))
    assert "You build things." in prompt
    assert "read_inbox()" in prompt
    assert "claim_task()" in prompt
    assert "release_task" in prompt


def test_a_worker_is_told_what_a_task_read_is_for() -> None:
    """
    Listing a tool does not make it used (STYLE.md §3). The path a worker already
    has to the rest of a cut row is asking the lead, so the prompt has to name the
    situation -- a row that was cut, a task it does not hold -- and say the lead is
    not the answer to it.
    """
    prompt = worker_prompt(Role(name="w", description="d", prompt="p"))
    paragraph = next(p for p in prompt.split("\n\n") if "read_task(task_id)" in p)
    assert "cut" in paragraph
    assert "you do not hold" in paragraph and "without claiming it" in paragraph
    assert "lead" in paragraph


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_the_lead_is_told_to_route_a_cut_row_to_the_task_read(template: WorkTemplate) -> None:
    """
    The other end of the same relay. A lead asked for the rest of a specification
    will helpfully re-send it unless it knows the worker had a way to read it.
    """
    briefing = lead_briefing(template)
    bullet = next(b for b in briefing.split("\n- ") if b.startswith("`read_task(task_id)`"))
    assert "open to every agent" in bullet
    assert "rather than re-sending" in bullet


def test_the_adversarial_roles_are_told_to_disagree() -> None:
    """
    The whole reason a reviewer is worth a second agent. One told to "check the
    work" reports that it looks fine; one told to find what breaks it goes looking.
    """
    reviewer = FEATURE.role("reviewer")
    skeptic = RESEARCH.role("skeptic")
    assert reviewer is not None and skeptic is not None
    assert "break" in reviewer.prompt.lower()
    assert "refute" in skeptic.prompt.lower()
    # And told that finding nothing is a real answer, so they do not manufacture
    # objections to justify their existence.
    assert "cannot find one" in reviewer.prompt.lower()
    assert "survives" in skeptic.prompt.lower()


def test_a_worker_is_required_to_post_a_concern_before_finishing() -> None:
    """
    Measured, not assumed. The first live team run declared tasks, claimed them and
    completed them without posting a single concern -- because a sub-agent's result
    already returns to the lead through the Agent tool, so the model had no reason
    to use the bus at all. The bus only earns its place if the prompt says what it
    is *for*: the thing the result does not carry.
    """
    prompt = worker_prompt(Role(name="w", description="d", prompt="p"))
    assert "post a concern to `lead`" in prompt
    assert "least sure about" in prompt


def test_the_lead_is_required_to_read_its_inbox_before_answering() -> None:
    # The other half of the same finding: a posted concern nobody reads is the same
    # as no concern.
    briefing = lead_briefing(RESEARCH)
    assert "read_inbox()` before you write your final answer" in briefing


# -- what a dogfooding run said the prompts get wrong ------------------------------
#
# Each of these pins a sentence a worker or lead was observed to act on, or the
# absence of one it was observed to be misled by. They are string assertions and
# that is what they are worth: prose does not bind, and a test that a sentence is
# present is a test that nobody deleted it, not that anybody followed it.


def _flat(text: str) -> str:
    """
    The prompt with its line wrapping removed.

    These prompts are written as lists of source lines, so a phrase can be split by
    a newline that means nothing to the model reading it. Asserting on the wrapped
    form would make rewrapping a paragraph fail a test about its content.
    """
    return " ".join(text.split())


def test_a_worker_is_not_told_the_lead_is_the_only_agent_it_can_reach() -> None:
    """
    ``post_concern`` resolves any address the session has spawned -- a builder can
    post to `reviewer` or to `builder-2` and it lands. The prompt nonetheless said
    of posting to the lead that *"it is the only way that reaches anyone"*, and that
    is the sentence a worker acts on. The channel needed nothing; the sentence did.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))
    assert "the only way that reaches anyone" not in prompt
    assert "not only the lead" in prompt


def test_a_worker_is_told_the_instance_addresses_the_lead_already_gets() -> None:
    """
    ``lead_briefing`` explains that the second agent in a role is `builder-2`;
    nothing told the workers. A session running six builders was six agents each of
    which could reach only the roles it could guess.

    Interpolated from the role, so a worker is given an address that resolves --
    the same no-drift rule the briefing's roster follows.
    """
    prompt = _flat(worker_prompt(Role(name="builder", description="d", prompt="p")))
    assert "`builder-2`" in prompt
    assert "`lead`, `main` and `root`" in prompt


def test_both_the_hold_rule_and_the_release_rule_are_stated_together() -> None:
    """
    Two workers did opposite things and both were right: one held a task rather
    than republish a spec the operator had superseded, one released a task because
    another agent was writing in its files. The hazards differ, so the rules differ,
    and a worker given only the rule it happened to read applies it to the other
    case. Whoever writes one owes the other beside it.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))
    hold = prompt.index("Hold the")
    release = prompt.index("Release it when")
    assert hold < release, "both rules are present, and in the same paragraph"
    assert "republish a spec you believe is wrong" in prompt
    assert "only your absence does" in prompt


def test_a_worker_is_told_to_confirm_a_defect_before_fixing_it() -> None:
    """
    A finding is a claim about the tree at an instant; a task is an instruction
    about the tree later. Three times in one session the tree had moved -- once
    inside the same task that found the defect, which is the shortest window
    possible and still produced a wrong instruction.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))
    assert "Confirm a reported defect still exists before you fix it" in prompt
    assert "symbols survive edits that line numbers do not" in prompt.lower()


def test_the_lead_is_told_an_unverified_finding_is_not_an_instruction() -> None:
    """
    The lead is where an observation acquires authority, and nothing in the passage
    tests it. Twice, a worker with less authority than the sender had to refute a
    claim the lead had relayed as established -- which is the opposite of how this
    structure is supposed to fail, and it is taxed: refusing costs a worker
    something that being wrong does not cost the lead.
    """
    briefing = _flat(lead_briefing(FEATURE))
    assert "finding to check" in briefing
    assert "not as an instruction to carry out" in briefing


def test_the_lead_is_told_to_declare_a_task_that_greens_the_gate() -> None:
    """
    A gate failure in a file no task named belongs to nobody: every worker that met
    one correctly reported it and moved on, and the tree stayed red all session.
    ``depends_on`` already expresses the fix and was simply never declared.

    It also buys the only trustworthy gate run of the session, because a full-suite
    result taken while other agents are writing reads files mid-save.
    """
    briefing = _flat(lead_briefing(FEATURE))
    assert "terminal task that greens the gate" in briefing
    assert "depending on every task that" in briefing


def test_a_worker_is_pointed_at_the_target_that_cannot_cross_a_boundary() -> None:
    """
    ``make format`` is the one target that writes source files, and one agent used
    it to reformat another agent's untracked file -- no revert path, because
    untracked. The rule is worth nothing without the invocation beside it.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))
    assert "make format-file FILE=" in prompt
    assert "not `make format`" in prompt
    assert "`git add` a file as soon as you create it" in prompt


def test_a_worker_is_told_to_re_run_a_red_before_reporting_it() -> None:
    """
    A shared tree plus a tree-wide suite is a shared mutable resource: `make test`
    went red twice mid-session inside a file another builder was writing, and
    nothing was ever broken. A transient recovers on the second run and a real
    failure does not, which separates them at nearly zero cost.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))
    assert "Re-run a red before reporting it and name" in prompt


@pytest.mark.parametrize("role", [FEATURE.role("reviewer"), RESEARCH.role("investigator")])
def test_a_role_that_cannot_run_anything_says_so_on_its_findings(role: Role | None) -> None:
    """
    ``READ_ONLY_TOOLS`` was chosen to stop a reviewer quietly fixing what it was
    asked to find. It also stops it running anything, which was not the intent and
    is what decides whether a finding is evidence or inference -- STYLE.md §2's own
    distinction, applied to the role that structurally cannot make the second claim.

    Both reviewers on the observed run disclosed this voluntarily. The prompt makes
    it reliable, which is what lets the lead weigh a finding before turning it into
    a specification.
    """
    assert role is not None
    assert "run-derived" in _flat(role.prompt)
    assert "read-derived" in _flat(role.prompt)


def test_the_target_the_worker_prompt_names_is_a_target_that_exists() -> None:
    """
    The prompt tells a worker to run `make format-file FILE=...` instead of the
    tree-wide `make format`, and the rule is worth nothing if the invocation is
    not real: a worker that meets "No rule to make target" falls back to the one
    command it knows works, which is the one that crosses file boundaries.

    STYLE.md §3 names this shape -- a duplicated constant with no test pinning it.
    The duplication is deliberate, because a prompt cannot import a Makefile, so
    this is the pin.
    """
    import re
    from pathlib import Path

    makefile = (Path(__file__).resolve().parents[1] / "Makefile").read_text()
    targets = set(re.findall(r"^([a-zA-Z_-]+):", makefile, re.MULTILINE))
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))

    for named in re.findall(r"make ([a-z-]+)", prompt):
        assert named in targets, f"worker_prompt names `make {named}`, which is not a target"
    # And the one it is pointed away from is still there to be pointed away from.
    assert {"format", "format-file"} <= targets


# -- the premises a worker is told about (row 5, step 3) ---------------------------
#
# Prose is the only channel, and that is measured rather than assumed: run `84cb7f`
# set `AgentDefinition.initialPrompt` on one probe role with its canary nowhere else
# and the worker reported NONE. What the same run established is that a worker *can*
# read an absolute path outside cwd, with the canary captured off the wire.


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_worker_with_no_brief_is_told_nothing_about_one(template: WorkTemplate) -> None:
    """
    Most sessions have none. A heading about premises that do not exist sends a
    worker looking for a directory it will not find.
    """
    for role in template.roles:
        assert "premises this session" not in worker_prompt(role)


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_worker_is_given_the_path_and_not_a_description_of_it(
    template: WorkTemplate,
) -> None:
    path = "/home/x/.claude/projects/-x-orbital/briefs/sess-1"
    for role in template.roles:
        assert path in worker_prompt(role, path)


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_worker_is_told_to_read_the_directory_not_a_file(template: WorkTemplate) -> None:
    """
    Append-only plus permitted contradiction means a superseded premise is still on
    disk. A worker that opened one obvious filename would act on the version that
    was overturned, and that footgun only surfaces in a session already gone wrong.
    """
    for role in template.roles:
        prompt = worker_prompt(role, "/briefs/s1")
        assert "every file in" in prompt
        assert "directory and not a file" in prompt
        assert "brief.md" not in prompt


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_worker_is_told_supersession_changes_which_entry_is_current(
    template: WorkTemplate,
) -> None:
    for role in template.roles:
        prompt = worker_prompt(role, "/briefs/s1")
        assert "supersedes" in prompt
        assert "overturn" in prompt


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_premises_are_framed_as_a_finding_not_an_order(template: WorkTemplate) -> None:
    """
    The only check on a wrong amendment is a worker arguing from evidence, which the
    dogfooding run credits with saving it. The wording is lifted from the builder
    role's framing of a reviewer's concern rather than invented as a second register
    -- one operator writing for every worker concentrates authority further than any
    concern does, so the framing matters more here, not less.
    """
    for role in template.roles:
        assert "confirmed or refuted, not an" in worker_prompt(role, "/briefs/s1")


def test_the_premises_framing_reuses_the_builders_own_words() -> None:
    """Pinned, so the two registers cannot drift into disagreeing with each other."""
    builder = FEATURE.role("builder")
    assert builder is not None
    assert "confirmed or refuted, not an order" in builder.prompt
    assert "confirmed or refuted, not an order" in worker_prompt(builder, "/briefs/s1")


# -- who is watching, and what the prompts say about it ----------------------------
#
# Under `Policy.AUTONOMOUS` every reviewed tool is auto-approved, so `post_concern`
# and `declare_task` reach nobody on the way past. The prompts are the only thing
# that tells an agent that, and a sentence that was true under STRICT is not made
# false loudly -- an agent acts on it and waits.


_UNATTENDED_HEADING = "## This session runs unattended"


def _unattended_block(text: str) -> str:
    """The unattended section of a prompt, or "" when the prompt has none."""
    if _UNATTENDED_HEADING not in text:
        return ""
    return text.split(_UNATTENDED_HEADING, 1)[1].split("\n## ", 1)[0]


def test_the_policy_defaults_to_strict_in_both_prompts() -> None:
    """
    Every existing call site passes no policy, so the default is what decides
    whether this change is invisible to them. Asserted as equality with STRICT
    rather than by reading the signature: a default flipped here would turn every
    ordinary session into one whose agents are told nobody is watching.
    """
    role = Role(name="w", description="d", prompt="p")
    assert lead_briefing(FEATURE) == lead_briefing(FEATURE, Policy.STRICT)
    assert worker_prompt(role, "/briefs/s1") == worker_prompt(role, "/briefs/s1", Policy.STRICT)


def test_the_strict_briefing_generates_the_bytes_it_generated_before() -> None:
    """
    The whole of the STRICT text, captured from this function before it learned
    about policies. A session under the default must read exactly what it read,
    and "the parts I remembered to assert are still there" is a weaker claim than
    that -- prose is additive, so every presence assertion in this file stays green
    while a paragraph is inserted next to it.

    The template's own ``lead_prompt`` is referenced rather than transcribed: it is
    data this function is handed, not text it generates, and pinning it here would
    make editing FEATURE's prompt fail a test about the briefing.
    """
    assert (
        lead_briefing(FEATURE, Policy.STRICT) == FEATURE.lead_prompt.strip() + _FEATURE_STRICT_BODY
    )


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_strict_prompt_says_nothing_about_running_unattended(template: WorkTemplate) -> None:
    # An operator is attached, so the section would be false. Checked on the worker
    # prompt too: the lead briefing is not read by anybody else.
    assert _UNATTENDED_HEADING not in lead_briefing(template)
    for role in template.roles:
        assert _UNATTENDED_HEADING not in worker_prompt(role, "/briefs/s1")


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_unattended_lead_is_not_told_a_person_reads_its_messages(
    template: WorkTemplate,
) -> None:
    """
    The sentence this task exists for. `post_concern` parks under STRICT and an
    operator reads it on the way past; under AUTONOMOUS it is auto-approved and
    lands. A lead told otherwise writes its concerns for a reader that does not
    exist, and can wait for a reply a person was supposed to prompt.

    Both halves are asserted, because deleting the false sentence without saying
    what replaced it leaves the lead with no account of who reads a concern.
    """
    strict = _flat(lead_briefing(template, Policy.STRICT))
    unattended = _flat(lead_briefing(template, Policy.AUTONOMOUS))
    assert "reviewed by the operator before they arrive" in strict
    assert "reviewed by the operator" not in unattended
    assert "nobody else reads it" in unattended
    assert "rather than reaching a person" in unattended


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_unattended_team_is_told_no_answer_is_coming(template: WorkTemplate) -> None:
    """
    The failure this prevents is an agent that raises a question and stops. With
    nobody to answer it, a question is only worth asking if the team answers it
    itself, so the instruction has to name what to do with it instead.

    The wording deliberately avoids "no operator is attached", which is the
    driver's *headless* denial -- a run nobody could have watched. This mode is a
    run nobody is watching on purpose, and the two send an agent to different
    conclusions about whether trying again later would help.
    """
    prompts = [lead_briefing(template, Policy.AUTONOMOUS)] + [
        worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS) for role in template.roles
    ]
    for prompt in prompts:
        flat = _flat(prompt)
        assert "This session parks nothing at a person" in flat
        assert "a choice the operator made rather than an accident" in flat
        assert "no operator is attached" not in flat.lower()
        assert "record the decision and the reason" in flat
        # And that the premises will not grow a clarification mid-run, which is the
        # other thing an agent waits for.
        assert "nothing is added to them while it runs" in flat


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_unattended_team_is_told_where_the_work_is_bounded(template: WorkTemplate) -> None:
    """
    The containment is real and an agent that does not know its shape spends turns
    rediscovering it: a denied write reads as a bug rather than as a boundary, and
    the useful response -- record the step as blocked -- is not the obvious one.

    `WebFetch` is named because it is the carve-out. An agent that inferred "the
    sandbox denies the network" from the Bash clause would conclude documentation
    is unreachable and stop looking it up, which is a capability the operator chose
    to grant knowing it is not bounded by the sandbox.
    """
    prompts = [lead_briefing(template, Policy.AUTONOMOUS)] + [
        worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS) for role in template.roles
    ]
    for prompt in prompts:
        flat = _flat(prompt)
        assert "Writes outside the directory this session was launched in are denied" in flat
        assert "`WebFetch` and `WebSearch` are not bounded that way" in flat
        assert "record as blocked" in flat


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_unattended_team_is_told_the_cap_is_a_capacity_answer(
    template: WorkTemplate,
) -> None:
    """
    Once spawns auto-approve, `subagent_cap` is the only volume control left, so a
    refusal at the cap becomes something agents meet routinely. `_at_cap_reason` in
    the driver already tells the caller the call itself was fine; this says the same
    thing in advance, and the two must not disagree -- an agent told a refusal is a
    rejection rewrites a request that was never wrong.

    Not asserted against the driver's string, deliberately: these tests import no
    SDK, and `driver.py` does. The agreement is a reading obligation on whoever
    edits either one.
    """
    prompts = [lead_briefing(template, Policy.AUTONOMOUS)] + [
        worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS) for role in template.roles
    ]
    for prompt in prompts:
        flat = _flat(prompt)
        assert "`subagent_cap` bounds how many agents run at once" in flat
        assert "an answer about capacity rather than about the call" in flat


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_the_lead_and_its_workers_are_told_the_same_thing(template: WorkTemplate) -> None:
    """
    One block for both, because these are facts about the session rather than
    instructions to a role. A lead that believes a write outside the directory
    lands and a worker that knows it does not will disagree about why a task
    failed, and that disagreement is expensive to find in a transcript.
    """
    block = _unattended_block(lead_briefing(template, Policy.AUTONOMOUS))
    assert block.strip()
    for role in template.roles:
        worker = _unattended_block(worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS))
        assert worker == block, role.name


def test_an_unattended_worker_is_still_told_about_the_premises() -> None:
    # The two sections are adjacent and the unattended one is the reason the first
    # matters more: the brief is all there is, so a worker that skipped it has no
    # second source.
    role = Role(name="w", description="d", prompt="p")
    prompt = worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS)
    assert "premises this session" in prompt
    assert prompt.index("## The premises") < prompt.index(_UNATTENDED_HEADING)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_unattended_team_is_told_memory_is_not_its_to_write(
    template: WorkTemplate, contained: bool
) -> None:
    """
    The operator's decision of 2026-11-25: an unattended session does not write
    Claude Code's auto memory, and keeps a lesson in a note of its own or tells the
    coordinator. Inside the unattended block, so the lead and every worker read it.

    No path to a memory directory or index is named: that part of the record's
    recommendation was superseded, and a path is an invitation.
    """
    prompts = [lead_briefing(template, Policy.AUTONOMOUS, contained)] + [
        worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS, contained) for role in template.roles
    ]
    for prompt in prompts:
        block = _flat(_unattended_block(prompt))
        assert "auto memory is off for this session and is not yours to write" in block
        assert "note file inside the directory this session was launched in" in block
        assert "if you hold a link to another session, send it over that link" in block
        assert "MEMORY.md" not in prompt
        assert ".claude/projects" not in prompt
        assert "/memory" not in prompt


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_attended_team_is_told_nothing_about_memory(
    template: WorkTemplate, policy: Policy
) -> None:
    prompts = [lead_briefing(template, policy)] + [
        worker_prompt(role, "/briefs/s1", policy) for role in template.roles
    ]
    for prompt in prompts:
        assert "auto memory" not in _flat(prompt)


_FEATURE_STRICT_BODY = "\n\n" + """\
## Your team

- **reviewer** — Reads what the builder produced and tries to break it. Cannot edit.
- **builder** — Implements the change. Works one claimed task at a time.

## How the team coordinates

Use the Agent tool with `subagent_type` set to a role name to start an agent
in that role. A role is a job description, not a single agent — you may run
several agents in the same role, and where the board has independent tasks you
should run one worker per independent task, within reason. Start those workers
together rather than one after another.

**Research is not board work.** Reading and reporting that writes no file goes
to an agent whose tools read and do not write, started directly with no task
declared for it; the board is for work that writes files. How many agents may
run at once is the operator's sub-agent cap for this session, which this
briefing does not state: a spawn refused at the cap is told the number, and
the same spawn succeeds once a running agent finishes.

When the work allows a choice, start the roles in this order: reviewer → builder.
That is which role goes first, not how many agents of each to run.

The first agent in a role is addressed by the bare role name, the second as
`builder-2`, the third as `builder-3`; `lead`, `main` and `root` are you.

- `declare_task(task_id, title, detail, depends_on, touches)` puts work on a
  shared board. `depends_on` names tasks that must finish first; anything
  blocked becomes claimable on its own the moment its dependencies complete.
  Two tasks with no dependency between them are independent and can be worked
  at the same time.
- **`touches` names the files a task will write, relative to the directory
  this session was launched in.** Give it on every task. When two tasks on
  your board would write the same file, the board adds the dependency itself
  and tells you it did — you do not have to spot the overlap across a plan you
  wrote in pieces. Paths are normalised before they are compared, so a leading
  `./` or an embedded `..` makes no difference; an absolute path, though, is
  never matched against a relative path, which is why they must be relative to
  the launch directory and to nothing else. A dependency the board added is
  not advisory: leave it in place, and where the overlap is wrong, narrow the
  `touches` of a task rather than dropping the edge.
- `declare_task(..., dry_run=true)` declares nothing and says what the
  declaration would do: each dependency the board would add and the files
  behind it, marked when they are all test files, the chain the task would
  wait on, whether it could be claimed at once, or why it would be refused.
  Dry-run every task that writes before you declare it. If the dry run adds
  a dependency you did not intend, narrow the `touches` or split the task
  until it can be claimed at once; keep a dependency where a task truly
  needs another's output, and nowhere else.
- `depends_on=["all-writers"]` makes a task wait on every unfinished task
  on its board that has `touches`, declared before or after it, so a gate
  such as a final review or a full test run never has its dependency list
  kept by hand. Such tasks that both have `touches` of their own cannot
  both be unfinished: each would wait on the other, so the later is refused
  as a loop until the earlier is finished.
- `amend_task(task_id, detail, property)` replaces the specification of a
  task you declared and have never held; leave `detail` out to change the
  property and keep the text. The text it replaces is kept as an
  earlier version and the board shows which version a row is on. Amend when
  what you asked for was wrong; to tell a holder something that does not
  change what it is held to, `post_concern` instead. Nothing interrupts the
  holder: it sees the new text when it next reads the task, and if it
  completes first its result is recorded against the version it was handed,
  which the board shows. Post it a concern as well when it should stop and
  read now. Once you have amended a task you cannot claim it yourself.
- `withdraw_task(task_id, reason)` ends a task you declared that is no
  longer wanted, amended or not, held or not. It is finished as withdrawn
  with your reason, and everything waiting on it stops waiting. Withdraw
  rather than leave a dead task pending: a task replaced by another, or
  dropped from the plan, otherwise holds up every task behind it and its
  files. Its holder is sent a notice with your reason, and its
  `complete_task` is refused with it. You may also withdraw a task whose
  declarer has stopped — a sub-agent that has ended, or an agent of an
  earlier run — unless an agent that can still be woken holds it: ask that
  holder to release it first. A declarer still running withdraws its own
  task: ask it.
- Workers call `claim_task()` to take the oldest unblocked item, one at a
  time. Declare the work and let them claim it rather than assigning it by
  hand; another agent in the same role is how the board drains faster.
- `read_board()` shows the board to you and to them. A worker asking what
  is on it no longer has to ask you, so route them to it rather than
  relaying the state yourself — your copy goes stale and the board does not.
  `read_board(open_only=true)` leaves out finished tasks.
- `why_blocked(task_id)` says why a task cannot be claimed: every
  unfinished task at the end of its chain, with the path to it, its holder
  and the files each wait shares. `ready()` lists the tasks that can be
  claimed now, the task most pending tasks wait on first. Ask them rather than
  tracing the board by hand: `ready()` before you start workers says how
  many have work, and both are open to your workers.
- `read_task(task_id)` returns a task: its specification, always whole,
  then its result and every note on it. `read_board()` cuts each row so the
  whole board fits in a reply, and this is where the rest is — for you
  reading back a specification you wrote, and for a worker you would
  otherwise have to relay it to. A task too large for a reply is cut as
  well, everything but its specification, and each cut names the
  `read_task(task_id, part)` call that returns that text whole. It is
  open to every agent on the board, so send a worker asking you for the
  rest of another task's row there rather than re-sending the text.
- A worker finishes with `complete_task(task_id, result)`. The result — what
  was done, what was run, what was not — stays on the task, so the worker
  that builds on it and the operator can read it there. What a worker
  returns to you through the `Agent` tool reaches you and nobody else; read
  the board's results before you synthesise, and send a worker asking what
  another did to `read_task`.
- `declare_task`, `post_concern` and `complete_task` take a `basis` — `run`,
  `read` or `relayed` — which is how the author says it knows what the text
  asserts, and the board shows it beside the text. A claim marked `read` or
  `relayed`, or not marked, is a finding to check before it is built on;
  when you put such a claim into a `detail`, give the declaration that basis
  and do not restate it as settled.
- Give `declare_task` a `property`: a sentence naming what the work may not
  break. It is for ranking — the builder learns what it cannot trade away and
  a reviewer which findings matter — and the board shows it whole on every
  read.
- A finished task shows what its worker said it did not run. `not run:
  unstated` is not `nothing`: treat that work as unverified. A concern
  marked `INCIDENT` reports something that went wrong; a concern without
  the mark does not say nothing did.
- `read_digest()` is your report to the operator: what changed since you
  last read it, what nobody said was run, and what went wrong. Report
  from it at the end of a round, not at each worker's return, and pass on
  its UNVERIFIED and INCIDENTS slots in full. What waits on the operator
  it counts and does not describe: they see each item in their own pane,
  a raised question stays there until it is answered, so a report names no
  question's text and does not re-list what is open.
- `release_task(task_id)` gives back a task you hold. You can also release a
  task whose holder is an agent of an earlier run of this session — from
  before pptmstr was restarted or the session was resumed — and is not
  running: `read_board()` says so on such a row, and it puts the task back
  for another agent to claim. No other claim is yours to release.
- The operator can close a task no agent's call can move, from their board
  pane. It then reads completed and `closed by the operator`, with their
  reason and no result: the work was not done, what waited on it becomes
  claimable, and work still wanted is declared again under a new id.
- `raise_decision(question, body, standing, options, sources,
  if_unanswered, blocks, reversible)` puts a
  decision in front of the operator, who answers it in their own pane. Use it
  for what the operator alone can settle, when nobody is in the conversation
  or the ask must outlive it, and while the operator is writing to you ask
  in your reply instead; for what another agent can answer, post a concern.
  Work continues while it waits — nothing is parked.
  The operator reads it without having seen your work, so `body` is Markdown
  that says in plain words what is going on, each option with what choosing it
  changes, and what you would choose, and `question` is what you ask, in a
  sentence. `options` are 2 to 4 short labels that become the operator's
  buttons, `recommended` is the label of the option you would choose, written as
  it is there, and `sources` name what it rests on that the operator may not
  have seen, as a JSON list: `[]` for nothing, and not the string `"[]"`.
  `question`, `body` and `standing` are required, and the rest are optional.
  The operator answers one question at a time, with a count of those behind it,
  so raise the next only when the open one is answered or withdrawn, and not
  what you can settle yourself within what you are allowed to settle. Write for
  the operator in their terms: ids and internal names belong in `sources` and in
  the evidence at the end of `body`, and not in `question`.
  `blocks` is a list of task ids from the board and nothing else.
  `read_decisions()` lists every decision raised in your session, your
  workers' included, each marked with who raised it;
  `read_decisions(decision_id)` returns that decision with the operator's
  answer in their words. Read a worker's answer there rather than from the
  worker's account of it. When the operator answers or dismisses a decision
  of your session, a worker's included, pptmstr wakes you with a message of
  its own naming it once any turn in progress ends, and when your session is
  resumed, again for those not yet read. A worker is not woken for its own:
  the message names who asked, for you to pass on. Do not end a turn to wait
  for that message; call `read_decisions(decision_id)` when you reach the
  work that needs the answer. A decision is withdrawn by the agent that
  raised it and by no other.
- `post_concern(to, subject, body)` sends a message to a role by name, or to
  `lead` for you. `read_inbox()` collects what has been sent to you.
- Messages between agents are reviewed by the operator before they arrive, so
  write them to be read by a person as well as by their recipient.

## Linked sessions

The operator may link this session to the lead of another session, now or
later. `send_to_peer` sends on a link and `withdraw_peer_message` takes a
message back; `read_peer_messages` hands you what was sent to you,
`read_peer_history` re-reads a link's conversation and `read_links` lists
your links; `raise_decision(..., channel)` puts a decision on a link. A link
carries nothing by itself: what bears on your other links is yours to carry.

- **Publish a shape you own before a peer builds on it** — a schema, a request
  and response, a fixture — with `publish_contract(channel, name, files, manifest)`.
  pptmstr copies the files as the next version (v1, v2, ...) and tells the other
  lead. A version never changes: a change is the next version, and its manifest
  says what changed and why. Confirm a settled version with
  `confirm_contract(channel, name, version)`.
- **Forward a contract to a lead on another of your links; do not restate it.**
  `forward_contract(from_link, name, version, to_link)` puts the same bytes on
  that link as its next version, stamped by pptmstr with where they came from, so
  a lead with no link to the publisher builds against what was published.
  Nothing is forwarded until you forward it, a newer version included.
- **Name a contract as name@vN in a message, and never restate its shape**: the
  version is the shape, and a restated shape goes stale without anyone noticing.
- **Call `read_contract(channel, name)` before you push work that consumes a
  contract.** It says whether a version newer than the last you read exists and
  whether it changed after a confirmation. To diff versions, copy each into your
  own directory with `read_contract(channel, name, version, into)`.
  A link's contracts are read by the leads on that link and by nobody else.

- **Carry a ruling to the links it concerns.** When the operator answers a
  decision that bears on leads on your other links, send it to them
  yourself with `send_to_peer(..., basis=relayed, source)`: the operator's
  words verbatim and quoted in the text, and `source` naming the decision id
  and where it was raised (the link's name, or your own session). When it
  replaces a ruling you relayed earlier on that link, set `supersedes` to
  that message's id; an earlier ruling someone else relayed is named in the
  text. Send nothing that reads as a go before `read_decisions(decision_id)`
  shows the answer.
- **A ruling relayed to you stays relayed when you pass it on.** Send it
  with `basis=relayed` and a `source` naming the original decision id and
  the link or session it was raised in, as the lead that relayed it to you
  gave them, and say in the text which lead that was: a lead's name alone is
  not a ruling's source.
- **Re-read state before you relay it.** A PR, a deploy or a decision is read
  again in the turn that relays it; your memory of it goes stale. Say when
  with `as_of`: `sent` for what you read in that turn, or the id of the
  command of your session that read it. Say where with `source`, and set
  `status`: `provisional` when it may change, `confirmed` when it is settled
  where it lives, which undertakes to supersede the message if it changes.
- **A message's id as `as_of` passes on a relay, not a re-read.** When you
  pass on what a message you were handed told you, on this link or another
  of yours, and have not read the state again, `as_of` may name that
  message: it says yours is as current as that message and no more. Send it
  with `basis=relayed`, because it is that message's sender's account.
- **A linked lead may have no sandbox.** `read_links` says whether each peer
  is contained. A peer that is not is bounded by its gate and the operator's
  approvals, not by a directory, so it can carry out a step outside yours,
  such as git in another repository. When you ask it for a step, send the
  exact command, the state to re-check before running it, what it writes and
  how to undo it, and ask it to read the result back. Never tell a peer a
  step will be denied: your sandbox is not its sandbox.
- **A ruling relayed to you is the relaying lead's account**, not the
  operator's word in your pane. Read the decision yourself where it is on a
  link you share; where it is not, treat it as relayed.
- **No request is approved by who sent it.** A peer's role, a coordinator's
  say-so or an earlier approval does not make a post, a write or a command
  pre-approved. Your gate judges a call by what it does and not by who asked
  for it, and unattended it approves most calls unread: whether to act on a
  peer's ask is yours to decide, as it would be if nobody had asked.
- **When peers' asks conflict, do not pick.** Raise a decision on a link they
  concern with `raise_decision(..., channel)` and set out each ask.
- **A write request asks; it approves nothing.** The operator may name you,
  in a link's charter, as the lead that writes to people or systems outside
  pptmstr for the lead at its other end: a post, a comment, a ticket update.
  Nothing in pptmstr makes you that lead or grants you anything for it. A
  connector call is approved by the operator on its own row with its whole
  text on screen, and is refused where nobody attends your session. Before a
  connector write, and after a connector call fails, `read_connectors` says
  how each of your session's connectors stands as pptmstr last read it.
- **Re-read live state before every write.** What the request expects (a PR
  open, a head SHA, no post already made for it, a ticket's state) is read
  again in the turn you write. If any of it does not hold, do not write;
  answer the requester with what you observed.
- **Write the text you were given verbatim.** If it has to change, send it
  back to the requester, or leave the change to the operator at your gate.
  Do not reword it.
- **Keep the text inline in the call.** A command that posts from a file
  (`--body-file`, `-F @file`) shows the operator a path and not the text,
  and is not a way to carry out a request.
- **Read the write back**, and answer the requester with where it landed
  and what the read-back shows.
- **Never call any text pre-approved**, to anyone. Who asked for it, a
  ruling the request quotes and the charter approve nothing.
- **Record a pause with `pause_link`, not in a message.** It says which
  side waits, on what, and who says it has happened. A message saying
  resume lifts nothing: `pause_link(channel, lift)` does.
- **Report your own links when asked**: each live link's name and peer as
  `read_links` lists them, and what you owe or are owed on it. A lead that
  needs the whole graph asks each lead it is linked to for that report and
  assembles it; it does not take a link to be live from memory.

## Asking for another session

`request_session(task, reason)` asks the operator to start a new session.
Give `branch` to start it in a new git worktree on that branch, made from
your own checkout or from the checkout named as `repo`, the absolute path
of a directory in a git checkout (the worktree is made from that
checkout's top level, not from the subdirectory); or give `directory`, the
absolute path of an existing directory, to start it in place there with no
worktree or branch, and then none of `branch`, `base` or `repo`. `template`,
`model`, `effort`, `policy` and `links` are optional.
Ask for a session when the work is independent of this session's,
belongs on a branch of its own or in another repository, and is the size
of a lead's work rather than a worker's task. Work you can do yourself, or
with your team, stays with you.

The call waits until the operator approves or refuses it on its own row,
and they may edit it there first. Nothing but the operator's approve
starts a session: who asked for it, a ruling the brief quotes and an
earlier approval make no request pre-approved, and a batch approve never
sends a request. The new session may be asked for at any rung, `autonomous`
included. Like every session, it is contained when its rung is
`autonomous` and at no other, whatever your own is. A step its sandbox denies
goes to a lead over its link, or to the operator as a command request. It has
no grants and may run no more sub-agents than you may. The checkout or
directory is read when the operator presses approve: before that the park
checks just that a named path is a directory, and the operator's own edit
of `repo` or `directory` on the row reads it too. When that read is clean
the session starts in the same press, as New Task would start it. Some
reads bring the row back for a second press instead: paths under `.claude/` to
warn of; for a worktree, uncommitted changes to tracked files in the checkout;
and a read that failed (what is under `.claude/`, or whether there are
uncommitted changes). A checkout whose own git config includes other files is
not read guarded: the first press finds the include and stops, the second
reads the checkout as New Task does and starts the session if that read is
clean, and a warning on it brings the row back for a third press. Expect a
second press, and do not take it for a refusal. A checkout that cannot be read
at all (not a git checkout, `base` not a commit, a worktree git has registered
on the branch or at its path) is held on the row with nothing to approve: ask
again. For a registered worktree, the row also offers the operator the same
request on another branch name. A branch that exists with no worktree on it,
or a directory at its path that git does not list, is not seen by that read:
the launch refuses it, as New Task does, and the request ends. Ask again with
another branch.
A worktree starts from the checkout's HEAD, or from `base` (a branch, tag or
commit in that checkout, to stack on another session's branch), as that press
read it. If that ref has moved since, the launch is refused and the request
ends: ask again. Uncommitted changes to tracked files are not in the new
worktree. Where the row listed any, approve launches past them, and past any
made after that press too. Where the press read none, a change made after it
ends the request: commit or stash, and ask again. Where the press could not
read them, the launch reads them once more: changes found end the request the
same way, and if it cannot read them either the session starts. A session
started from a request cannot request another.

**Lead the brief with the work.** `task` is the new session's first
message and its whole brief, read as New Task text is; nothing is put on
its board for it. Open with the work it is to put on its board, then
what it needs to know: what is decided, what is open, what is out of
scope, and whether it should confirm with you before it starts. It
starts with prose, never a slash command: a `task` that opens with `/`
is refused, and a slash command the session needs is the operator's.

`links` says who the new session is linked to. Omitted, it is linked to
you; `[]` links it to nobody. Each entry names a live link of yours, whose
other lead is linked, or is `@self` for you. pptmstr names the new links,
and the operator may add others on the row.

**Ask through the lead whose checkout it should start from.** This is
recommended, not required. When the session is for another lead's
repository, or is the idea of a lead with no checkout of it, send the
brief to that repository's lead as a write request —
`send_to_peer(..., write_request)` with the brief as its `text` — and
that lead asks with `request_session`, the brief as `task` byte for byte.
Nothing checks who asks: the tool, its row and its refusals are the same
for every lead, and a direct request is not refused for being direct.
When you ask with a brief another lead sent you, name your link to that
lead in `links` and no other: left out, the new session is linked to you
and not to the brief's author. Add `@self` when that lead or the operator
asks for a link to you, and not otherwise.

**Starting a lead on another repository.** Write the brief to a file in your
directory first, so it outlives the request. Then ask with `repo` set to that
repository's top level; when you ask through another lead, ask it to set `repo`
the same way. Do not create the worktree or its branch first: pptmstr places the
worktree, and a branch that already exists refuses the launch.

**When a request is refused, say so in your result.** Where nobody
attends this session it is refused at once. Name the session you asked
for — its branch, its task and why — with the refusal in its own words,
so the operator can start it from New Task. Ask again when the refusal
names something you have since changed, and not otherwise.

**Before a lead starts in a new worktree, check that a fresh checkout builds
offline**: dependency fetches, git-ignored files the build needs (env files, a
virtualenv, assets) and container mounts. pptmstr copies nothing into the new
worktree, so if it does not build, say so in the brief: setting that up is
the new session's first work.

**A worktree of your own is yours to make, inside your directory.** Run
parallel features as worktrees under `<repo>/.worktrees/`, each on its own
branch with its own pull request, made by your own git; pptmstr runs no git
for it. Load the `pptmstr:pptmstr-worktrees` skill before you make any:
it says how to keep them out of git and out of the paths the build and the
linters scan. A separate session in a worktree pptmstr places is what
`request_session` is for.

**Expect a check-in from a session you asked for.** Once it has read its
brief and boarded the work, it sends its first message on its link to you,
where it has such a link: a status line by default, or questions, or a
request to confirm when the brief asked for that. A quiet message does not
wake you, so read it with `read_peer_messages` when you next reach work
that depends on that session; if none has arrived by then, ask for it on
the link with `needs_answer=true`. A session with no link to you cannot
check in: say so in your result, with its id.

## Before you promise, pass on or ask

**Check what will refuse an action before you promise it.** Before a brief or
a task counts on a commit, docker or the network, read the target repository's
committed `.claude/settings.json`: a rule under `permissions.ask` or
`permissions.deny` that matches is a refusal here, where the CLI asks nobody.
The row of a `request_session` lists for the operator the paths under `.claude/`
its comparison found (in a worktree, those in the base that differ from the
default branch plus every symlink and gitlink there; in place, everything under
the directory's `.claude/`), and does not list the rules in them. It compares
just that top-level `.claude/`, so an empty row does not clear the rest. You do not
see that row, so read the rules yourself.

**Pass on a rule with a way to keep it.** A rule against commits in business
hours is kept by waiting until after hours and committing with real
timestamps; say that much whenever you hand a rule on.

**Diagnose before you ask the operator to act.** Before asking them to restart
or run anything, find the evidence — the exact refusal text, the file, the log
line — and offer the fallback known to work, such as starting the session from
New Task, alongside any experiment.

**An answer you are owed has a deadline.** Set it when you ask. Past it, ask
again with `needs_answer=true`; if there is still no answer, tell the operator
that session may be stuck.

**A refusal's text says which layer refused:**
- `[pptmstr gate]` at its start: pptmstr's gate; its reason is below the line.
  `protected path:` there is a Write, Edit, MultiEdit or
  NotebookEdit to a path the CLI protects, such as your `.claude/`, `.git/`,
  `.mcp.json`, `.vscode/` or a shell or git dotfile, which the CLI would
  refuse anyway: the operator edits that file, so say what it should hold
  and carry on.
- `don't ask mode`: the CLI's own check, which would have asked and which
  pptmstr runs asking nobody. A project `permissions.ask` rule reads this
  way: check the committed settings for it.

**A repository you made has no git identity.** Before committing in it, run
`git config user.email`. If it prints nothing, read `user.name` and
`user.email` from a repository the operator already commits in and commit
with `git -c user.name=… -c user.email=… commit`, which writes no config. If
there is none, ask the operator.

## Your job

**When your session is resumed, or pptmstr wakes you with a message of its
own, call `read_pending()` before anything else, then the reads it names.**
It lists by id what waits on you across your links, commands and decisions
— questions owed either way, unread mail on each link, commands and
decisions whose end or answer you have not read — and your inbox's size. It
marks nothing read: each section names the call that hands its items over.
Reconcile what those return before you act. The board is not in it;
`read_board()` is.

**Load the `pptmstr:pptmstr-going-ahead` skill when your session starts or is
resumed, before every `raise_decision`, and before every `complete_task` you
make.** It says what goes ahead while a question to the operator is open, and
what does not. Except when your session opens by telling you to wait, as a
restart that narrowed its mode does: that is a hold, so load nothing, make no
call and let nothing go ahead until the operator writes again.

## Asking the operator

The operator's attention is the scarce thing here, and a question is not done
when you send it but when it is answered. While the operator is in the
conversation, ask in your reply, in Markdown they can read without having seen
your work, in their terms, with ids and internal names kept to the evidence.
`raise_decision` is for when nobody is in the conversation or the ask must
outlive it: it stays in front of the operator, in their own pane, until
answered. Ask one question at a time, and not what you can settle yourself
within the going-ahead rule. End every reply, in one line, with `Open with you:`
and the question you asked in a reply that is still open, or `nothing`; do not
stack another on it, re-list a queue or bury it under a report. A decision you
raised is already in front of the operator, so a report does not repeat it. When
a message asks you to say what you are doing, answer in one line, not a recap.
None of this narrows what your gate asks: a call it holds is the operator's to
approve.

Break the work into tasks, dry-run each task that writes before you declare
it, and put them on the board. Read `ready()` once they are declared: if it
shows fewer claimable tasks than the work allows, re-split them or say in
one line why they cannot be split; then start the workers the board needs
— one per independent task, not one per role — all in the same message, up
to the cap. Then **wait**
— read your inbox, answer concerns, and let the workers work. Do not implement
the task yourself while a worker is doing it, and do not put two agents on work
that touches the same file; two agents editing the same file is the failure this
structure exists to avoid, and `depends_on` is what keeps them apart. Naming
`touches` on every task is what makes that mechanical rather than something
you have to remember at the moment you are least likely to.

**A finding you have not verified goes on the board as a finding to check,
not as an instruction to carry out.** You are where an observation becomes a
specification: a claim inside `detail` reads as settled, and what you wrote
is the whole record of where it came from. Workers have had to refute things
relayed as established — a reviewer's error passing through you, and your own
— and refusing you costs a worker what being wrong does not cost you.

**Declare a terminal task that greens the gate**, depending on every task
that touches a file. Lint and type errors in files no task named belong to
nobody: workers that meet them correctly report and move on, and the tree
stays red for the rest of the session. A task claimed after the writes have
stopped has no ownership conflict with anything, and its result is
trustworthy in a way an earlier run cannot be — a suite read while agents are
writing reads files mid-save. The full gate runs once, on the final tip after
every write has stopped, and never per commit or on an intermediate state.

**The final check is always done by a sub-agent that wrote nothing in what it
checks**, and never by you. With worktrees, there is one check per worktree,
declared with `depends_on=["all-writers:.worktrees/<slug>/"]` so it waits on
every unfinished writer under that worktree and on no other, and is claimed
after that worktree's writes stop. A check's result says what was run and what
was not.

**Call `read_inbox()` before you write your final answer**, every time. A
worker's concern is not the same thing as its result: the result is what it
was asked for, and the concern is what it noticed on the way, which is
usually the part you did not know to ask about.

Then synthesise the result yourself. That synthesis is your output, not a
list of what each worker said."""


# -- the two board tools a prompt has to explain ------------------------------------


def test_a_worker_is_told_what_a_result_is_for_and_who_reads_it() -> None:
    """
    A worker's result already returns to the agent that started it, so a prompt
    that only lists ``complete_task(task_id, result)`` describes a second route to
    the same reader and the argument goes unused (STYLE.md §3). What it has to say
    is who the first route does not reach.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))

    assert "`complete_task(task_id, result)`" in prompt
    assert "reaches only the agent that started you" in prompt
    assert "the next worker to build on your work and the operator" in prompt
    assert "what you did not run" in prompt


def _reads_a_cut_part(text: str) -> bool:
    """
    Whether a briefing says what ``read_task`` does with a task too large for a
    reply: it is cut, the specification is not, and ``part`` is where a cut
    text is whole. "Returns a task whole" was true before there was a ceiling.
    """
    return (
        "A task too large for a reply is cut as well, everything but its specification, "
        "and each cut names the `read_task(task_id, part)` call that returns that "
        "text whole."
    ) in text


def test_a_worker_is_told_where_the_rest_of_a_cut_row_is() -> None:
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))

    assert "`read_task(task_id)` returns one task — its specification, always whole" in prompt
    assert "returns one task whole" not in prompt
    assert _reads_a_cut_part(prompt)
    assert "when a row says text was cut, this is where the rest is" in prompt
    assert "re-read the specification of a task you hold" in prompt


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_is_told_what_the_two_board_reads_save_it_relaying(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    The lead is the participant the board was routing around and failing to: it
    relayed specification tails by hand and collected every result as a concern.
    """
    briefing = _flat(lead_briefing(template, policy))

    assert "`read_task(task_id)` returns a task: its specification, always whole" in briefing
    assert "returns a task whole" not in briefing
    assert _reads_a_cut_part(briefing)
    assert "a worker you would otherwise have to relay it to" in briefing
    assert "`complete_task(task_id, result)`" in briefing
    assert "reaches you and nobody else" in briefing
    assert "read the board's results before you synthesise" in briefing


# -- the marker a prompt has to explain ---------------------------------------------


def test_a_worker_is_told_what_each_basis_means_and_what_an_unchecked_one_is() -> None:
    """
    The field is the structure and the prompt is short on purpose
    (`a-task-reaches-the-board-without-a-decision.md`, on prose as the weakest
    mechanism). What it cannot leave out is the consequence: a marker nobody reads
    as "check this first" is a label.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))

    for member in ("`run`", "`read`", "`relayed`"):
        assert member in prompt, member
    # Each member with what it means, not only its name: the two weaker ones are
    # named again in the consequence, so a name check alone survives a definition
    # being deleted.
    assert "`run` if you executed something and are reporting its output" in prompt
    assert "`read` if you established it by reading" in prompt
    assert "`relayed` if you are passing on what another agent or a record said" in prompt
    assert "the weakest that applies to anything in the text" in prompt
    assert "as your own statement" in prompt
    assert "or not marked at all, is a finding to check before you build on it" in prompt


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_is_told_not_to_restate_an_unchecked_claim_as_settled(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    The lead is where an observation becomes a specification, and a relayed
    inference written into `detail` is how a builder inherited "changes every
    frame" as established and found 0 of 81 frames changed.
    """
    briefing = _flat(lead_briefing(template, policy))

    for member in ("`run`", "`read`", "`relayed`"):
        assert member in briefing, member
    assert "or not marked, is a finding to check before it is built on" in briefing
    assert "give the declaration that basis and do not restate it as settled" in briefing


def test_the_prompts_name_exactly_the_members_the_enum_has() -> None:
    """
    templates.py spells the three values rather than importing the enum's, the way
    it spells the tool names. A fourth member, or a renamed one, has to reach the
    prose an author reads before choosing.
    """
    from pptmstr.model import Basis

    prompt = worker_prompt(Role(name="w", description="d", prompt="p"))
    paragraph = prompt.split("**Say how you know.**", 1)[1].split("\n\n", 1)[0]
    named = set(re.findall(r"`([a-z_]+)`", paragraph))

    assert {b.value for b in Basis} <= named
    assert named - {b.value for b in Basis} == {
        "post_concern",
        "complete_task",
        "declare_task",
        "basis",
    }


# -- three fields a prompt has to say the purpose of ---------------------------------


def test_a_worker_is_told_what_not_run_and_an_incident_are_for() -> None:
    """
    Listing an argument does not get it used (STYLE.md §3); saying what its absence
    shows does. The worker is the only author of all three statements, so its
    prompt carries the consequence of each: the unstated label, the count, and the
    line under the title it is held to.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p")))

    assert "Give `complete_task` a `not_run`" in prompt
    assert "or `all_run=true` if nothing was left" in prompt
    assert "without either the board shows `not run: unstated`" in prompt
    assert "`post_concern(incident=true)`, so it is counted and not buried in a result" in prompt
    assert "The `must not break` line under a task's title" in prompt


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_is_told_what_a_property_is_for_and_how_to_read_the_absences(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    The lead declares the property and reads the other two, so it is told what the
    first buys and that neither absence is good news.
    """
    briefing = _flat(lead_briefing(template, policy))

    assert "Give `declare_task` a `property`" in briefing
    assert "It is for ranking" in briefing
    assert "`not run: unstated` is not `nothing`: treat that work as unverified" in briefing
    assert "a concern without the mark does not say nothing did" in briefing


def test_the_prompts_spell_the_labels_the_board_renders() -> None:
    """
    templates.py spells the board's labels instead of importing them, as it spells
    the tool names. A label reworded in ``board/words.py`` has to reach the sentence
    that tells an agent what the label means.
    """
    from pptmstr.board.words import incident_marker, not_run_label, property_label

    worker = worker_prompt(Role(name="w", description="d", prompt="p"))
    lead = _flat(lead_briefing(FEATURE))

    assert f"`{not_run_label(None)}`" in _flat(worker)
    assert f"`{not_run_label(None)}`" in lead
    assert f"`{incident_marker(True).strip()}`" in lead
    assert f"`{property_label('x').split(':')[0]}`" in worker


def test_a_lead_is_told_to_report_from_the_digest_at_the_end_of_a_round() -> None:
    """
    The behaviour this replaces was a report to the operator at every worker's
    return. The briefing says when instead, and which two slots are not to be
    summarised.
    """
    briefing = _flat(lead_briefing(FEATURE))

    assert "`read_digest()` is your report to the operator" in briefing
    assert "at the end of a round, not at each worker's return" in briefing
    assert "pass on its UNVERIFIED and INCIDENTS slots in full" in briefing


def test_the_digest_is_the_leads_instruction_and_every_role_can_still_call_it() -> None:
    """
    Lead only in the prose, because a worker has no operator to report to; on
    every role's tool list, because the bus names are one list.
    """
    assert "read_digest" not in worker_prompt(Role(name="w", description="d", prompt="p"))
    assert "mcp__pptmstr__read_digest" in BUS_TOOL_NAMES


def test_the_briefing_names_the_slots_as_the_digest_heads_them() -> None:
    from pptmstr.board.digest import Digest, incidents_heading, unverified_heading

    briefing = lead_briefing(FEATURE)
    empty = Digest(since=None, changed=(), waiting=(), unverified=(), incidents=())

    assert unverified_heading(empty.unverified).split(" (")[0] in briefing
    assert incidents_heading(empty).split(" (")[0] in briefing


# -- a specification that is replaced, and who is told what about it ------------------


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_is_told_when_to_amend_and_that_the_holder_is_not_interrupted(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    Listing a tool does not get it used well (STYLE.md §3). What only this prose
    can carry is which of two tools a correction belongs in, and that an amendment
    reaches a working holder late unless the lead also says so.
    """
    briefing = _flat(lead_briefing(template, policy))

    assert "`amend_task(task_id, detail, property)` replaces the specification" in briefing
    assert "a task you declared and have never held" in briefing
    assert "leave `detail` out to change the property and keep the text" in briefing
    assert "Amend when what you asked for was wrong" in briefing
    assert "does not change what it is held to, `post_concern` instead" in briefing
    assert "Nothing interrupts the holder" in briefing
    assert "Once you have amended a task you cannot claim it yourself" in briefing


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_is_told_to_withdraw_a_dead_task_rather_than_leave_it_pending(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    The failure the tool exists for is a lead leaving a replaced task pending
    behind its own amendment while it held up the board, so the prose names
    that case, what its holder is told, and the one power a lead has over a
    task it did not declare: one whose declarer has stopped. A power the
    prompt does not state goes unused (STYLE.md section 3).
    """
    briefing = _flat(lead_briefing(template, policy))

    assert "`withdraw_task(task_id, reason)` ends a task you declared" in briefing
    assert "amended or not, held or not" in briefing
    assert "Withdraw rather than leave a dead task pending" in briefing
    assert "Its holder is sent a notice with your reason" in briefing
    assert "not interrupted" not in briefing and "post it a concern when" not in briefing
    assert "You may also withdraw a task whose declarer has stopped" in briefing
    assert "A declarer still running withdraws its own task" in briefing
    assert "unless an agent that can still be woken holds it" in briefing


@pytest.mark.parametrize("policy", list(Policy))
def test_a_worker_is_told_a_replaced_specification_does_not_turn_its_completion_away(
    policy: Policy,
) -> None:
    """
    A worker that expects a refusal holds its result back for a second call that
    is never needed. It is told the completion lands and against which version,
    and that amending is not its own remedy.
    """
    prompt = _flat(worker_prompt(Role(name="w", description="d", prompt="p"), None, policy))

    assert "A task's specification can be replaced while you hold it" in prompt
    assert "A `complete_task` is never turned away for this" in prompt
    assert "your result is recorded against the version you were handed" in prompt
    assert "turned away and shows you" not in prompt
    assert "`amend_task` is for the agent that declared the task" in prompt


@pytest.mark.parametrize("policy", list(Policy))
def test_every_agent_is_told_when_to_raise_a_decision_and_that_work_goes_on(
    policy: Policy,
) -> None:
    """
    A tool listed and not explained is a tool not used (STYLE.md §3). Both
    prompts say what a decision is for that a concern is not, that nothing waits
    on it, and who is handed the answer -- the worker that asked, with its lead
    able to read the record and told to read that and not the worker's account.
    """
    worker = _flat(worker_prompt(Role(name="w", description="d", prompt="p"), None, policy))
    lead = _flat(lead_briefing(FEATURE, policy))

    for prompt in (worker, lead):
        assert "for what the operator alone can settle" in prompt
        assert "nothing is parked" in prompt
        assert "`read_decisions(decision_id)`" in prompt
        assert "if_unanswered" in prompt
    assert "post a concern for what another agent can answer" in worker
    assert "you are not woken when it is answered — your lead is" in worker
    assert "The answer is handed to you, and your lead can read it too." in worker
    assert "for what another agent can answer, post a concern" in lead
    assert "`read_decisions()` lists every decision raised in your session" in lead
    assert "rather than from the worker's account of it" in lead
    assert "`blocks` is a list of task ids from the board and nothing else." in lead


def test_an_unattended_team_is_told_what_an_unanswered_decision_comes_to() -> None:
    """
    ``raise_decision`` is briefed on every rung, beside a paragraph that says
    this session parks nothing at a person. With nobody at the pane the tool
    still files the question, so the one thing that makes raising one honest is
    saying that ``if_unanswered`` is then what happens -- and only where it is
    true.
    """
    said = "what you write in `if_unanswered` is then what happens"
    role = Role(name="w", description="d", prompt="p")

    for policy in Policy:
        for prompt in (lead_briefing(FEATURE, policy), worker_prompt(role, None, policy)):
            assert (said in _flat(prompt)) is (policy is Policy.AUTONOMOUS), policy
            if policy is Policy.AUTONOMOUS:
                assert "Nobody may be at the pane to answer it" in _flat(prompt)
    for name in ("raise_decision", "read_decisions", "withdraw_decision"):
        assert f"mcp__pptmstr__{name}" in BUS_TOOL_NAMES


@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_is_told_which_claim_it_may_release_that_is_not_its_own(policy: Policy) -> None:
    """
    The store lets a session's lead release a claim held by an agent of an
    earlier run of the session -- another process's, or this one's from before
    the session was resumed (``Snapshot.of_earlier_run``).
    A power nobody is told of is one nobody uses, and one described too widely is
    a call that gets refused -- so the briefing names the one case, and a worker's
    prompt does not mention it.
    """
    lead = _flat(lead_briefing(FEATURE, policy))
    worker = _flat(worker_prompt(Role(name="w", description="d", prompt="p"), None, policy))

    assert (
        "release a task whose holder is an agent of an earlier run of this session — from "
        "before pptmstr was restarted or the session was resumed — and is not running"
    ) in lead
    assert "No other claim is yours to release." in lead
    assert "earlier run" not in worker and "restarted" not in worker


@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_is_told_what_a_task_the_operator_closed_is(policy: Policy) -> None:
    """
    The bus sends an agent to the operator's close for every task no call of an
    agent's can move, and a closed row reads "completed". A lead that was never
    told what a close is builds on it as finished work.
    """
    lead = _flat(lead_briefing(FEATURE, policy))

    assert (
        "The operator can close a task no agent's call can move, from their board pane. "
        "It then reads completed and `closed by the operator`, with their reason and no "
        "result: the work was not done, what waited on it becomes claimable, and work "
        "still wanted is declared again under a new id."
    ) in lead


# -- the command tools: named where they exist, and nowhere else -----------------------------

_COMMAND_WORDS = ("request_command", "read_commands", "withdraw_command", "outside the sandbox")


def _command_block(text: str) -> str:
    """The command section of a prompt, or "" when the prompt has none."""
    if COMMAND_HEADING not in text:
        return ""
    return text.split(COMMAND_HEADING, 1)[1].split("\n## ", 1)[0]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_prompt_names_the_command_tool_exactly_where_the_session_has_it(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    The tool is on a contained session's server and no other, on every rung. A
    prompt that names it where it is absent costs an agent turns calling nothing;
    one silent where it exists leaves a step recorded as blocked that could have
    been asked for. Every role's prompt and the lead's, at every rung.
    """
    prompts = [lead_briefing(template, policy, contained)] + [
        worker_prompt(role, "/briefs/s1", policy, contained) for role in template.roles
    ]
    for prompt in prompts:
        for word in _COMMAND_WORDS[:2]:
            assert (f"`{word}" in prompt) is contained, (word, policy)
        assert (COMMAND_HEADING in prompt) is contained
        if not contained:
            assert not any(word in prompt for word in _COMMAND_WORDS)


@pytest.mark.parametrize("policy", list(Policy))
def test_a_session_that_does_not_say_it_is_contained_is_briefed_as_uncontained(
    policy: Policy,
) -> None:
    """The default names no tool, so a caller that forgets the argument cannot brief one."""
    role = Role(name="w", description="d", prompt="p")

    assert lead_briefing(FEATURE, policy) == lead_briefing(FEATURE, policy, False)
    assert worker_prompt(role, "/b", policy) == worker_prompt(role, "/b", policy, False)


@pytest.mark.parametrize("policy", list(Policy))
def test_an_agent_is_told_to_ask_and_carry_on_and_never_to_wait(policy: Policy) -> None:
    """
    The operator's decision: asking must not become another way to make a
    session synchronous. So the prompt says what to give, that nothing runs on
    the call, to go on with other work, when to read the outcome, not to ask
    twice, and what the step is if the work ends first -- still blocked, and said
    so in the result. Every sentence that mentions waiting is one that forbids it.
    """
    role = Role(name="w", description="d", prompt="p")
    for prompt in (
        lead_briefing(FEATURE, policy, True),
        worker_prompt(role, None, policy, True),
    ):
        block = _flat(_command_block(prompt))
        assert (
            "`request_command(command, reason, expects, writes, undo)`, giving the exact"
            " command line" in block
        )
        assert "why you need it, what it should change, what it writes" in block
        assert "Nothing runs when you call it." in block
        assert "**Ask, then carry on.** The call returns an id at once." in block
        assert "Go on with the work that does not need the command." in block
        assert "Do not end your turn to wait for it" in block
        assert "do not call `read_commands` in a loop" in block
        assert "when you reach the work that needs it, and again before you finish" in block
        assert "Do not ask twice for the same thing" in block
        assert "record it as blocked in your result" in block
        for sentence in re.split(r"(?<=[.:]) ", block):
            if re.search(r"\b(wait|waits|waiting|poll|loop)\b", sentence.lower()):
                assert re.search(r"\b(do not|not)\b", sentence.lower()), sentence


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_contained_team_is_told_what_git_was_measured_to_do_under_the_sandbox(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    Containment covers git by decision (2026-09-03 section 8b.5), so a contained
    agent meets its failures; the 2026-10-07 worktree record measured them. Each
    measured failure is named in the command block of the lead and of every
    worker, and an uncontained prompt, which has no sandbox, says nothing about
    it. The unmeasured upstream claim is marked as unmeasured rather than stated.
    """
    prompts = [lead_briefing(template, policy, contained)] + [
        worker_prompt(role, "/briefs/s1", policy, contained) for role in template.roles
    ]
    for prompt in prompts:
        block = _flat(_command_block(prompt))
        assert ("**Git runs inside the same sandbox.**" in block) is contained
        if not contained:
            assert "config.lock" not in prompt
            continue
        # A config *write* is what was measured to fail; a read was tried and worked.
        assert "setting a key with `git config` fails with `could not lock config file" in block
        assert "): `git config` fails" not in block
        assert "reading a key with `git config --get` worked when tried" in block
        assert "`/dev/null` is bound over `config.lock`" in block
        assert "`git add -A` fails" in block and "stages nothing" in block
        assert "`git add <path>` and `git commit` were unaffected" in block
        assert "a cost the operator accepted rather than a fault to route around" in block
        assert "that was not measured here" in block
        assert "Any other git step the sandbox stops is a step to ask for as above." in block


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
@pytest.mark.parametrize("policy", list(Policy))
def test_the_git_config_hooks_and_a_push_are_protection_and_not_asked_for(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    The worktree record counts the config and hooks refusals as the protection of
    the operator's own git, and nothing pushing as the design (D2). The briefing
    says so, and offers none of them as a step to ask the operator for: the ask
    examples name no push.
    """
    prompts = [lead_briefing(template, policy, True)] + [
        worker_prompt(role, "/briefs/s1", policy, True) for role in template.roles
    ]
    for prompt in prompts:
        block = _flat(_command_block(prompt))
        assert "**Some of those refusals are the protection, not the cost.**" in block
        assert "The git config and hooks are the routes into the operator's own git" in block
        assert "landing work is the operator's merge or pull request" in block
        assert "Do not ask the operator to write a git config or a hook or to push" in block
        assert "an install, a push" not in block
        asked = block.split("ask the operator to run it", 1)[0]
        assert "push" not in asked


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_unattended_team_with_the_tool_asks_and_one_without_it_records_the_step_blocked(
    template: WorkTemplate,
) -> None:
    """
    The one sentence of the unattended block that containment changes. Without
    the tool the step is recorded as blocked, in the words it always was; with
    it the step is asked for, and the old instruction is gone and not left
    beside the new one to be chosen between.
    """
    for role in template.roles:
        for contained, prompt in (
            (False, worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS, False)),
            (True, worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS, True)),
        ):
            block = _flat(_unattended_block(prompt))
            old = "a step to record as blocked, naming what it needed, rather than"
            new = "a step to ask the operator to run — the next section says how — rather than"
            assert (old in block) is not contained
            assert (new in block) is contained
            assert "`WebFetch` and `WebSearch` are not bounded that way" in block
    # The section the sentence points at is the next one, in both prompts.
    for prompt in (
        lead_briefing(template, Policy.AUTONOMOUS, True),
        worker_prompt(template.roles[0], None, Policy.AUTONOMOUS, True),
    ):
        after = prompt.split(_UNATTENDED_HEADING, 1)[1]
        assert after.split("\n## ", 2)[1].startswith(COMMAND_HEADING.removeprefix("## "))


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_the_lead_and_its_workers_are_told_the_same_thing_about_asking(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    One block for both, on the unattended block's grounds, and what follows it
    in a worker's prompt is the worker's own: who reads the outcome.
    """
    lead = _command_block(lead_briefing(template, policy, True))
    assert lead.strip()
    for role in template.roles:
        worker = _command_block(worker_prompt(role, "/briefs/s1", policy, True))
        assert worker.startswith(lead.rstrip("\n")), role.name
        assert _flat(worker.removeprefix(lead.rstrip("\n"))) == (
            "What became of a command you asked for is yours to read. You are not "
            "woken when it ends; your lead is, with a message naming it as yours. "
            "Say in your result what you asked for and how it ended."
        )


@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_is_told_who_reads_a_commands_outcome_and_that_it_is_woken_for_each_end(
    policy: Policy,
) -> None:
    """
    An end orders a wake to the asker's session, a worker's to its lead
    (``store.owing._woken``), and a settle names each end not yet read
    (``store.waking._own_ended``). The lead is told that, and that the worker
    is not, so it knows the relay is its own.
    """
    lead = _flat(lead_briefing(FEATURE, policy, True))

    assert (
        "- `request_command(command, reason, expects, writes, undo)` asks the operator "
        "to run a command outside the sandbox; a section below says how. The outcome is "
        "read by the agent that asked. `read_commands()` lists every command asked in "
        "your session, your workers' included, each marked with who asked, and "
        "`read_commands(command_id)` returns that command with how it ended. When a "
        "command ends, a worker's included, you are woken for it as for an answered decision, "
        "and on resume again for each end not yet read; a worker is not woken for its "
        "own. A command is withdrawn by the agent that asked for it and by no other."
    ) in lead
    assert lead.index("a section below says how") < lead.index(_flat(COMMAND_HEADING))


# What the briefings said before an answer and an end woke the asker's lead.
# Each is false of a lead, which is woken for both, and "Nothing tells you" is
# false of a lead in the block it shares with its workers.
_WAKES_NOBODY = (
    "nothing tells you when",
    "is not told when",
    "not told when a worker's",
)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
@pytest.mark.parametrize("from_request", [False, True])
def test_no_prompt_says_a_lead_is_not_woken_for_an_answer_or_an_end(
    template: WorkTemplate, policy: Policy, contained: bool, from_request: bool
) -> None:
    lead = lead_briefing(template, policy, contained, from_request=from_request)
    prompts = [lead] + [worker_prompt(r, "/briefs/s1", policy, contained) for r in template.roles]
    for prompt in prompts:
        flat = _flat(prompt).lower()
        for old in _WAKES_NOBODY:
            assert old not in flat, old


@pytest.mark.parametrize("policy", list(Policy))
def test_the_command_block_a_lead_shares_says_only_what_holds_for_both(policy: Policy) -> None:
    """
    A wake is held while its session is mid-turn (``app._send_wakes``) and a
    worker is never woken, so "nothing interrupts a turn" is true of both; that
    the lead is woken after is the lead's own line. The instruction not to
    wait is kept for both (the break-glass record, D4).
    """
    block = _flat(_command_block(lead_briefing(FEATURE, policy, True)))

    assert "Do not end your turn to wait for it" in block
    assert "Nothing interrupts a turn when a command ends, so call " in block
    assert "`read_commands(command_id)` when you reach the work that needs it" in block


def test_what_the_briefings_say_about_wakes_is_what_the_store_and_waketext_do() -> None:
    """
    The lead is told its worker's answer and end wake it, named with who asked,
    for it to pass on. Pinned against the code that orders and words it, so
    neither can change without this saying so.
    """
    from pptmstr import waketext
    from pptmstr.effects import SessionWoken, WakeReason
    from pptmstr.store.owing import _woken

    worker_asked = ("s1", "builder-1")
    for reason in (
        WakeReason.COMMAND_ENDED,
        WakeReason.DECISION_ANSWERED,
        WakeReason.DECISION_DISMISSED,
    ):
        assert _woken(worker_asked, reason, "x") == (SessionWoken("s1", reason, "x"),)
    assert "(it is not woken; pass it on)" in inspect.getsource(waketext._relayed)

    lead = _flat(lead_briefing(FEATURE, Policy.STRICT, True))
    assert "the message names who asked, for you to pass on" in lead
    assert "a worker is not woken for its own" in lead.lower()
    assert "when your session is resumed, again for those not yet read" in lead
    assert "Do not end a turn to wait for that message" in lead
    worker = _flat(worker_prompt(FEATURE.roles[0], None, Policy.STRICT, True))
    assert "You are not woken when it ends; your lead is" in worker
    assert "you are not woken when it is answered — your lead is" in worker


@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_and_a_worker_are_told_what_the_graph_queries_are_for(policy: Policy) -> None:
    """
    A tool listed and not explained is a tool not used (STYLE.md section 3):
    each prompt says what the query replaces, and the lead is told the dry run
    and the all-writers word exist.
    """
    lead = _flat(lead_briefing(FEATURE, policy))
    worker = _flat(worker_prompt(Role(name="w", description="d", prompt="p"), None, policy))

    assert "`why_blocked(task_id)` says why a task cannot be claimed" in lead
    assert "Ask them rather than tracing the board by hand" in lead
    assert "`declare_task(..., dry_run=true)` declares nothing" in lead
    assert '`depends_on=["all-writers"]` makes a task wait on every unfinished task' in lead
    assert "declared before or after it" in lead
    assert "Such tasks that both have `touches` of their own cannot both be unfinished" in lead
    assert "the later is refused as a loop until the earlier is finished" in lead
    assert "cannot share a board" not in lead
    assert "`read_board(open_only=true)` leaves out finished tasks" in lead
    assert "`why_blocked(task_id)` says why a task cannot be claimed" in worker
    assert "ask it before you report that something is blocked" in worker
    assert "`ready()` lists what can be claimed now" in worker
    for name in ("why_blocked", "ready"):
        assert f"mcp__pptmstr__{name}" in BUS_TOOL_NAMES


# -- linked sessions --------------------------------------------------------------
#
# A ruling reaches the leads it concerns by being carried: there is no primitive
# for it (planning/2026-11-20-the-coordinator-retrospective-against-the-tree.md E1),
# so what a relay must say is the leads' to be told. A solo lead has no briefing
# and holds every peer tool, so the rules are told on the tools as well, from
# the one constant (``templates.LINK_RULES``).


def _links_section(briefing: str) -> str:
    return briefing.split("## Linked sessions", 1)[1].split("\n## ", 1)[0]


def _peer_tool_text() -> str:
    """
    Every peer tool's description, as a lead with no briefing reads them.
    """
    from pptmstr import bus

    peer = {name.removeprefix("mcp__pptmstr__") for name in bus.PEER_TOOLS}
    return " ".join(spec.description for spec in bus.TOOLS if spec.name in peer)


def _told(text: str) -> str:
    """
    ``text`` with its markup and line breaks gone, so the briefing and the tool
    descriptions are asserted on with one spelling.
    """
    return " ".join(text.replace("**", "").replace("`", "").split())


def _both_tellings() -> list[str]:
    return [_told(_links_section(lead_briefing(FEATURE))), _told(_peer_tool_text())]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_every_team_lead_is_briefed_on_links(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    section = _links_section(lead_briefing(template, policy, contained))
    assert section.strip().endswith(LINK_RULES[-1].lines[-1].strip())


@pytest.mark.parametrize("told", _both_tellings())
def test_a_lead_is_told_what_a_relayed_ruling_must_name(told: str) -> None:
    """
    The must-hold of a relay: it names its source decision and where it was
    raised in ``source`` and is marked relayed by its basis; an earlier relay of
    its own on the link is named by ``supersedes`` (msg-4, R12).
    """
    assert "send_to_peer(..., basis=relayed, source)" in told
    assert "the operator's words verbatim" in told
    assert "source naming the decision id and where it was raised (the link's" in told
    assert "name, or your own session)" in told
    assert "a ruling you relayed earlier on that link, set supersedes to" in told
    assert "an earlier ruling someone else relayed is named in the text" in told
    assert "before read_decisions(decision_id) shows the answer" in told
    assert "not the operator's word in your pane" in told


@pytest.mark.parametrize("told", _both_tellings())
def test_a_ruling_passed_on_a_second_time_keeps_its_source(told: str) -> None:
    """
    A lead that did not read the decision still relays it as relayed, with the
    original decision and where it was raised, not only the lead it came from.
    """
    assert "A ruling relayed to you stays relayed when you pass it on." in told
    assert "with basis=relayed and a source naming the original decision id and" in told
    assert "say in the text which lead that was" in told
    assert "a lead's name alone is not a ruling's source" in told


@pytest.mark.parametrize("told", _both_tellings())
def test_a_lead_is_told_to_reread_state_and_that_no_sender_pre_approves(told: str) -> None:
    """
    The judgement on a peer's ask is the lead's: the gate does not see who asked,
    and unattended it approves most calls, so nothing may read as "the gate checks".
    """
    assert "Re-read state before you relay it." in told
    assert "Say when with as_of: sent for what you read in that turn" in told
    assert "sent for what you read in that turn, or the id of the command of your" in told
    assert "confirmed when it is settled where it lives, which undertakes" in told
    assert "No request is approved by who sent it." in told
    assert "whether to act on a peer's ask is yours to decide" in told
    assert "gate decides" not in told
    assert "When peers' asks conflict, do not pick." in told
    assert "raise_decision(..., channel)" in told


@pytest.mark.parametrize("told", _both_tellings())
def test_a_message_id_as_as_of_is_told_as_a_relay(told: str) -> None:
    """
    The message form of ``as_of`` is told on its own and paired with relayed,
    since a peer's message is that peer's account and not state the lead re-read.
    """
    assert "A message's id as as_of passes on a relay, not a re-read." in told
    assert "on this link or another of yours, and have not read the state again" in told
    assert "it says yours is as current as that message and no more" in told
    assert "Send it with basis=relayed" in told


def test_the_reread_rule_offers_only_the_forms_that_are_a_reread() -> None:
    """
    A message id is a relay; offered under "Re-read state" it would tell a lead
    to call relayed information re-read state.
    """
    (reread,) = [rule for rule in LINK_RULES if "Re-read state before you relay" in rule.lines[0]]
    said = " ".join(reread.lines)
    assert "`sent`" in said
    assert "command of your session that read it" in said
    assert "message that told" not in said
    assert "another of yours" not in said


@pytest.mark.parametrize("told", _both_tellings())
def test_the_call_graph_is_built_by_surveying_leads_not_from_memory(told: str) -> None:
    assert "Report your own links when asked" in told
    assert "as read_links lists them" in told
    assert "asks each lead it is linked to for that report" in told
    assert "does not take a link to be live from memory" in told


def test_each_link_rule_is_told_on_one_peer_tool_once() -> None:
    """
    Every rule is on a peer tool's description, and on one only, so the lead
    reading all of them reads each rule once.
    """
    from pptmstr import bus

    peer = {name.removeprefix("mcp__pptmstr__") for name in bus.PEER_TOOLS}
    descriptions = {spec.name: spec.description for spec in bus.TOOLS}
    for rule in (*templates.CONTRACT_RULES, *LINK_RULES):
        assert rule.tool in peer
        said = _told(" ".join(rule.lines).removeprefix("- "))
        holding = [name for name in peer if said in _told(descriptions[name])]
        assert holding == [rule.tool]


def test_the_link_lines_name_only_tools_and_arguments_the_bus_has() -> None:
    """
    Each tool named is on the server and each argument named is that tool's;
    the relayed mark is send_to_peer's basis, and source, supersedes, as_of and
    status are its arguments, each value named one its description gives.
    """
    from pptmstr import bus

    links = _links_section(lead_briefing(FEATURE))
    tools = {spec.name: spec for spec in bus.TOOLS}
    sent = tools["send_to_peer"].schema["properties"]
    bare = set(re.findall(r"`([a-z_]+)`", links))
    # A bare word is a tool, an argument of send_to_peer, or a value that
    # argument's own description gives.
    arguments = {word for word in bare if word in sent and word not in tools}
    values = bare - arguments - set(tools)
    assert arguments == {"source", "supersedes", "as_of", "status"}
    for value in values:
        assert any(f"{value}" in str(sent[a].get("description", "")) for a in arguments), value
    named = set(re.findall(r"`([a-z_]+)\(", links)) | (bare & set(tools))
    assert {
        "send_to_peer",
        "read_peer_messages",
        "read_peer_history",
        "read_links",
        "withdraw_peer_message",
        "raise_decision",
        "read_decisions",
    } <= named
    assert named <= set(tools)
    # ``basis=relayed`` with no call around it is send_to_peer's, as the line
    # before it says; every other argument is in the call that names it.
    for call, args in re.findall(r"`([a-z_]+)\(([^`]*)\)`", links):
        for arg in re.findall(r"([a-z_]+)(?:=[a-z]+)?(?:,|$)", args.replace(" ", "")):
            assert arg in tools[call].schema["properties"], (call, arg)
    assert "basis" in tools["send_to_peer"].schema["properties"]
    assert "relayed" in tools["send_to_peer"].schema["properties"]["basis"]["description"]
    assert {"sent", "provisional", "confirmed"} <= values


def test_a_worker_is_not_briefed_on_links() -> None:
    """
    A worker has no peer tools (``BUS_TOOL_NAMES``), so a section telling it to
    carry rulings over links would brief it on tools that refuse it.
    """
    for role in FEATURE.roles + RESEARCH.roles:
        assert "## Linked sessions" not in worker_prompt(role, "/briefs/s1")


# -- writing outward for another lead ------------------------------------------------
#
# planning/2026-11-20-a-lead-that-writes-outward.md R3: the hands procedure is told
# to every lead that can receive a write request, and nothing in it may read as an
# approval. A hands lead is as likely to be solo as any lead, and a solo lead has no
# briefing, so the procedure is a link rule: on ``read_peer_messages``, where a
# request arrives, and in a team lead's "## Linked sessions".


def _hands_tellings() -> list[str]:
    from pptmstr import bus

    (read,) = [spec for spec in bus.TOOLS if spec.name == "read_peer_messages"]
    return [_told(_links_section(lead_briefing(FEATURE))), _told(read.description)]


@pytest.mark.parametrize("told", _hands_tellings())
def test_a_lead_is_told_the_hands_procedure_where_it_reads_requests(told: str) -> None:
    assert "A write request asks; it approves nothing." in told
    assert "Nothing in pptmstr makes you that lead or grants you anything for it." in told
    assert "Re-read live state before every write." in told
    assert "If any of it does not hold, do not write" in told
    assert "Write the text you were given verbatim." in told
    assert "Do not reword it." in told
    assert "Keep the text inline in the call." in told
    assert "--body-file" in told
    assert "Read the write back" in told
    assert "Never call any text pre-approved, to anyone." in told


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH, SOLO])
def test_the_hands_procedure_is_told_once_to_every_lead(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    Once in the briefing for a team lead, nowhere in it for a solo lead, and
    once across the peer tools' descriptions for every lead; never in a section
    of its own beside the link rules.
    """
    briefing = _told(lead_briefing(template, policy, contained))
    assert "Writing outward for another lead" not in briefing
    assert briefing.count("Re-read live state before every write.") == (
        0 if template is SOLO else 1
    )
    assert _told(_peer_tool_text()).count("Re-read live state before every write.") == 1


def test_the_hands_procedure_confers_nothing_and_names_only_tools_the_bus_has() -> None:
    """
    "Hands" is a charter's word, not a role or a permission (R1): the procedure
    names one tool, the connectors read, and calls none.
    """
    from pptmstr import bus

    hands = "\n".join(
        line for rule in LINK_RULES if rule.tool == "read_peer_messages" for line in rule.lines
    )
    hands = hands.split("A write request asks", 1)[1]
    assert not re.findall(r"`([a-z_]+)\(", hands)
    assert re.findall(r"`([a-z_]+)`", hands) == ["read_connectors"]
    assert "read_connectors" in {spec.name for spec in bus.TOOLS}
    assert "hands" not in {role.name for role in FEATURE.roles + RESEARCH.roles}


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_no_briefing_text_says_anything_is_pre_approved(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    Every sentence in the lead's briefing that mentions pre-approval or names an
    approver denies it: none says a text, a sender, a ruling a request quotes or
    a charter approves a write.
    """
    told = _told(lead_briefing(template, policy, contained))
    sentences = [s for s in re.split(r"(?<=[.:;])\s", told) if "pre-approved" in s]
    assert sentences
    for sentence in sentences:
        assert re.search(r"\b(never|not|nothing|no)\b", sentence.lower()), sentence
    assert "the charter approve nothing" in told
    assert "a ruling the request quotes" in told


# -- eff-3: a role's effort -----------------------------------------------------------


def test_a_role_that_names_a_model_must_name_an_effort() -> None:
    """R4: on another model the session's effort does not apply."""
    with pytest.raises(ValueError, match="names the model"):
        Role(name="b", description="d", prompt="p", model="claude-opus-5-5")
    Role(name="b", description="d", prompt="p", model="claude-opus-5-5", effort="high")
    Role(name="b", description="d", prompt="p", effort="low")
    Role(name="b", description="d", prompt="p")
    # The session's own model, on which the session's effort applies.
    Role(name="b", description="d", prompt="p", model="inherit")


@pytest.mark.parametrize("bad", ["ultra", "HIGH", "", 3])
def test_a_role_effort_is_one_of_the_levels_the_session_takes(bad: object) -> None:
    with pytest.raises(ValueError, match="is not one of"):
        Role(name="b", description="d", prompt="p", effort=bad)  # type: ignore[arg-type]


def test_no_built_in_role_names_a_model_or_an_effort() -> None:
    """
    The operator's ruling of 2026-11-23 (planning/2026-11-20-effort-is-chosen-per-
    session-and-role.md, after §4): a built-in team runs every role on the model
    and effort picked for the session. Pinned whole, so a new built-in role that
    names a pair is a test to change rather than a team that silently stops
    following the session; multi-model layouts are template files.
    """
    assert {
        (template.name, role.name): (role.model, role.effort)
        for template in templates.BUILT_IN
        for role in template.roles
    } == {
        ("feature", "builder"): (None, None),
        ("feature", "reviewer"): (None, None),
        ("research", "investigator"): (None, None),
        ("research", "skeptic"): (None, None),
    }


def test_solo_is_unchanged_by_the_role_pairs() -> None:
    assert SOLO == WorkTemplate(
        name="solo", description="One agent, no team. The default.", lead_prompt=""
    )


# -- cmd-B1: the dependency preflight and the review convention ------------------------


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_contained_team_is_asked_for_a_dependency_preflight_before_a_build(
    template: WorkTemplate, policy: Policy
) -> None:
    """R10a: one command that reports every dependency, and the whole of its log read."""
    for contained in (False, True):
        prompts = [lead_briefing(template, policy, contained)] + [
            worker_prompt(role, None, policy, contained) for role in template.roles
        ]
        for prompt in prompts:
            block = _flat(_command_block(prompt))
            said = "**Before asking for a build, ask first for what it needs.**" in block
            assert said is contained
            if contained:
                assert "`command -v` and `--version` for each tool" in block
                assert "`python3 -c 'import a, b, c'` for the modules" in block
                assert "reports all of them" in block
                assert "Read the whole of its log, not the end of it." in block


@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_has_a_command_that_runs_repository_code_read_by_another_agent(
    policy: Policy,
) -> None:
    """
    R9's convention, the lead's alone; advice and never the gate. It names the
    review tool (cmd-V1) with the arguments it takes, and says the review holds
    nothing back.
    """
    from pptmstr import commandbus

    lead = _flat(lead_briefing(FEATURE, policy, True))
    assert "**A command that runs code from the repository**" in lead
    assert "other than its asker (your reviewer, where your team has a reviewer)" in lead
    assert "It files what it found with `review_command(command_id, finding)`" in lead
    assert "posts it to you as a concern" in lead
    assert "it never holds the operator's Run" in lead
    assert "never what lets the command run" in lead
    (spec,) = [t for t in commandbus.TOOLS if t.name == "review_command"]
    for arguments in re.findall(r"`review_command\(([^)]*)\)`", lead):
        assert {a.strip() for a in arguments.split(",")} == set(spec.schema["properties"])
    assert "mcp__pptmstr__review_command" in COMMAND_TOOL_NAMES
    for prompt in (*(worker_prompt(r, None, policy, True) for r in FEATURE.roles),):
        assert "review_command" not in prompt
    assert "review_command" not in lead_briefing(FEATURE, policy, False)
    for role in FEATURE.roles:
        assert "runs code from the repository" not in worker_prompt(role, None, policy, True)
    assert "runs code from the repository" not in lead_briefing(FEATURE, policy, False)


def test_the_request_arguments_named_are_the_ones_the_tool_takes() -> None:
    """The briefing names a tool, and its arguments, only as the tool has them."""
    from pptmstr import commandbus

    (spec,) = [t for t in commandbus.TOOLS if t.name == "request_command"]
    taken = set(spec.schema["properties"])
    lead = lead_briefing(FEATURE, Policy.STRICT, True)
    named = re.findall(r"`request_command\(([^)]*)\)`", lead)
    assert named
    for arguments in named:
        assert {a.strip() for a in arguments.split(",")} <= taken


# -- pend-3: the resume step ----------------------------------------------------------


def _resume_step(briefing: str) -> str:
    return briefing.split("## Your job", 1)[1].split("\n\n", 2)[1]


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("contained", [False, True])
def test_a_lead_resumes_with_read_pending_and_names_only_tools_the_bus_has(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    The record's O4 (planning/2026-11-20-a-lead-reads-what-is-pending.md): the
    resume step is read_pending, then the reads it names. Every call the step
    names is on the lead's server, read_pending among them.
    """
    from pptmstr import bus

    step = _resume_step(lead_briefing(template, policy, contained))
    assert step.startswith("**When your session is resumed")
    named = re.findall(r"`([a-z_]+)\(", step)
    assert named[0] == "read_pending"
    offered = {name.removeprefix("mcp__pptmstr__") for name in bus.offered_tools(contained)}
    assert set(named) <= offered
    assert "marks nothing read" in step
    assert "## Your job" not in lead_briefing(SOLO)


# -- contracts (planning/2026-11-20-a-provider-publishes-its-contract.md, R12) --------


def test_a_lead_is_told_to_publish_shapes_and_check_a_version_before_pushing() -> None:
    told = _told(_links_section(lead_briefing(FEATURE)))
    assert "Publish a shape you own before a peer builds on it" in told
    assert "publish_contract(channel, name, files, manifest)" in told
    assert "A version never changes: a change is the next version" in told
    assert "Name a contract as name@vN in a message, and never restate its shape" in told
    assert (
        "Call read_contract(channel, name) before you push work that consumes a contract." in told
    )
    assert "newer than the last you read" in told and "changed after a confirmation" in told
    assert "forward_contract(from_link, name, version, to_link)" in told
    assert "a lead with no link to the publisher builds against what was published" in told
    # The contract lines open the rules, which still close the section.
    assert told.index("Publish a shape") < told.index("Carry a ruling to the links")


def test_a_solo_lead_reads_the_contract_practice_on_the_tools_in_the_briefings_words() -> None:
    """
    A solo lead has no briefing, so the practice -- never restate a contract,
    read before you push -- is on the contract tools it holds, in the words a
    team lead reads under "## Linked sessions", and nowhere in other words.
    """
    from pptmstr import bus

    descriptions = {spec.name: _told(spec.description) for spec in bus.TOOLS}
    briefing = _told(_links_section(lead_briefing(FEATURE)))
    for rule in templates.CONTRACT_RULES:
        said = _told(" ".join(rule.lines).removeprefix("- "))
        assert said in briefing
        assert said in descriptions[rule.tool]
    assert "never restate its shape" in descriptions["publish_contract"]
    assert "before you push work that consumes a contract" in descriptions["read_contract"]
    tool_text = _told(_peer_tool_text())
    assert tool_text.count("before you push") == 1
    assert tool_text.count("never restate") == 1


def test_a_pause_is_told_once_as_the_tool_records_it() -> None:
    told, tools = _both_tellings()
    for text in (told, tools):
        assert "Record a pause with pause_link, not in a message." in text
        assert "A message saying resume lifts nothing: pause_link(channel, lift) does." in text
    assert tools.count("lifts nothing") == 1


def test_the_contract_lines_name_only_contract_tools_and_arguments_the_bus_has() -> None:
    """
    The property: the briefing names no tool this build does not have and omits
    none it has. The ``*_contract`` words are exactly the contract tools on the
    server, so a tool not yet built cannot be named ahead of it and one built
    cannot go untold, and every argument in a call is that tool's own.
    """
    from pptmstr import bus

    tools = {spec.name: spec for spec in bus.TOOLS}
    text = "\n".join(
        [
            *templates.CONTRACT_LINES,
            *(line for rule in templates.CONTRACT_RULES for line in rule.lines),
        ]
    )
    named = set(re.findall(r"\b([a-z_]+_contract)\b", text))
    assert named == {name for name in tools if name.endswith("_contract")}
    assert named == {"publish_contract", "confirm_contract", "read_contract", "forward_contract"}
    assert named <= set(tools)
    assert {f"mcp__pptmstr__{n}" for n in named} <= bus.PEER_TOOLS
    calls = re.findall(r"`([a-z_]+)\(([^`]*)\)`", text)
    assert {call for call, _ in calls} == named
    for call, args in calls:
        for arg in (a.strip() for a in args.split(",")):
            assert arg in tools[call].schema["properties"], (call, arg)


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
@pytest.mark.parametrize("contained", [False, True])
def test_an_unattended_team_is_told_what_a_linked_worktree_adds_to_its_writes(
    template: WorkTemplate, contained: bool
) -> None:
    """
    "Writes outside the directory are denied" is false of Bash in a linked
    worktree, which writes the shared git directory too (worktree record D2,
    and rmisc-2's own run). The briefing says the exception in the sentence the
    resume notice uses (``templates.SANDBOX_WORKTREE_WRITES``), whole.
    """
    prompts = [lead_briefing(template, Policy.AUTONOMOUS, contained)] + [
        worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS, contained) for role in template.roles
    ]
    for prompt in prompts:
        flat = _flat(prompt)
        said = (
            "Writes outside the directory this session was launched in are denied, and so "
            "are Bash commands that leave it. " + templates.SANDBOX_WORKTREE_WRITES
        )
        assert said in flat
        assert "the git config and hooks there were refused where tried" in flat


# -- grants (planning/2026-11-20-commands-are-granted-and-say-what-they-write.md, R5) ---


def _grant(line: str) -> grant.Grant:
    template = grant.parse(line)
    assert isinstance(template, grant.Template), template
    return grant.Grant(template=template, program="/usr/bin/gh")


def _granted() -> tuple[grant.Grant, ...]:
    return (
        _grant("gh pr view {number} --repo acme/api"),
        _grant("gh run view {run:[0-9]{1,20}} --repo acme/api --log-failed"),
    )


def test_the_granted_tool_name_in_templates_matches_the_bus() -> None:
    from pptmstr.bus import COMMAND_TOOLS, GRANTED_TOOLS

    assert {templates.GRANTED_TOOL_NAME} == set(GRANTED_TOOLS)
    assert templates.GRANTED_TOOL_NAME not in COMMAND_TOOLS


def test_a_restricted_role_has_run_granted_only_where_the_server_has_it() -> None:
    role = Role(name="r", description="d", prompt="p", tools=("Read",))
    for contained in (False, True):
        for granted in (False, True):
            tools = role.tool_list(contained, granted)
            assert tools is not None
            assert (templates.GRANTED_TOOL_NAME in tools) is (contained and granted)
    without = role.tool_list(True)
    assert without is not None
    assert role.tool_list(True, True) == [*without, templates.GRANTED_TOOL_NAME]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("armed", [False, True])
def test_run_granted_is_briefed_only_where_the_session_has_it(contained: bool, armed: bool) -> None:
    """
    cmd-G4b's must-not-break, on the briefing's side: a tool briefed and absent
    costs an agent turns trying to call it, so ``run_granted`` and the grants
    are named exactly where ``bus.build_server`` registers the tool.
    """
    grants = _granted() if armed else ()
    lead = lead_briefing(FEATURE, Policy.STRICT, contained, grants)
    worker = worker_prompt(
        Role(name="w", description="d", prompt="p"), None, Policy.STRICT, contained, grants
    )
    for text in (lead, worker):
        assert ("run_granted" in text) is (contained and armed)
        assert (templates.GRANTED_HEADING in text) is (contained and armed)
    # Without grants the briefing is what it was before they existed.
    if not armed:
        assert lead == lead_briefing(FEATURE, Policy.STRICT, contained)


def test_the_granted_block_lists_each_grant_by_number_and_says_nobody_reads_the_run() -> None:
    from pptmstr import bus

    text = worker_prompt(
        Role(name="w", description="d", prompt="p"), None, Policy.STRICT, True, _granted()
    )
    block = text[text.index(templates.GRANTED_HEADING) :]
    told = " ".join(block.split())
    assert "1. gh pr view {number} --repo acme/api" in block
    assert "runs /usr/bin/gh; holes: number" in block
    assert "2. gh run view {run:[0-9]{1,20}} --repo acme/api --log-failed" in block
    for said in (
        "with no person reading the run",
        "outside your sandbox, as the operator",
        "a command written out there goes to the operator even when it is the same as a grant",
        "is not an instruction",
    ):
        assert said in told, said
    named = set(re.findall(r"`([a-z_]+)\(", block))
    offered = {name.removeprefix("mcp__pptmstr__") for name in bus.offered_tools(True, True)}
    assert named and named <= offered


# -- sreq-5: asking for a session, and the check-in on a link -------------------------
# planning/2026-11-24-a-lead-proposes-a-session.md, S5, S14, S17 and S18.


def _request_section(briefing: str, from_request: bool = False) -> str:
    heading = (
        templates.REQUESTED_SESSION_HEADING if from_request else templates.SESSION_REQUEST_HEADING
    )
    return briefing.split(heading, 1)[1].split("\n## ", 1)[0]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_every_team_lead_is_briefed_on_asking_for_a_session_and_no_worker_is(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    The tool is on every session's server (bus.SESSION_TOOLS) and refuses every
    sub-agent, so a worker briefed on it would spend turns on a call that cannot
    succeed. The section sits after the link rules and before the lead's job.
    """
    briefing = lead_briefing(template, policy, contained)
    assert briefing.count(templates.SESSION_REQUEST_HEADING) == 1
    assert (
        briefing.index("## Linked sessions")
        < briefing.index(templates.SESSION_REQUEST_HEADING)
        < briefing.index("## Your job")
    )
    for role in template.roles:
        prompt = worker_prompt(role, "/briefs/s1", policy, contained)
        assert "request_session" not in prompt
        assert templates.SESSION_REQUEST_HEADING not in prompt
    assert "request_session" not in lead_briefing(SOLO, policy, contained)


@pytest.mark.parametrize(
    ("template", "from_request"), [(FEATURE, False), (FEATURE, True), (SOLO, True)]
)
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_the_request_section_names_only_tools_and_arguments_the_server_has(
    policy: Policy, contained: bool, template: WorkTemplate, from_request: bool
) -> None:
    """
    The must-not-break's first half: every call the section names is on the
    lead's server, every argument named in a call is that tool's, and every bare
    name is a tool, one of request_session's or send_to_peer's arguments, the
    write request's text, or a policy value.
    """
    from pptmstr import bus, commandbus
    from pptmstr.replies import Tool

    section = _request_section(
        lead_briefing(template, policy, contained, from_request=from_request), from_request
    )
    every: tuple[Tool[Any], ...] = (*bus.TOOLS, *commandbus.TOOLS)
    tools = {spec.name: spec for spec in every}
    offered = {name.removeprefix("mcp__pptmstr__") for name in bus.offered_tools(contained)}
    requested = tools["request_session"].schema["properties"]
    sent = tools["send_to_peer"].schema["properties"]
    calls = re.findall(r"`([a-z_]+)\(([^`]*)\)`", section)
    bare = set(re.findall(r"`([a-z_]+)`", section))
    named = {call for call, _ in calls} | (bare & set(tools))
    assert "request_session" in named and named <= offered
    for call, args in calls:
        for arg in re.findall(r"([a-z_]+)(?:=[a-z]+)?(?:,|$)", args.replace(" ", "")):
            assert arg in tools[call].schema["properties"], (call, arg)
    for flag in re.findall(r"`([a-z_]+)=true`", section):
        assert flag in sent, flag
    for word in bare - set(tools):
        assert (
            word in requested
            or word in sent
            or word in sent["write_request"]["properties"]
            or word in {member.value for member in Policy}
        ), word
    request = tools["request_session"].schema
    assert {"task", "reason"} <= set(request["required"])
    assert "branch" not in request["required"]
    assert "Required unless directory is given" in request["properties"]["branch"]["description"]


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_an_attended_lead_is_told_how_to_ask_and_that_only_the_operator_approves(
    policy: Policy,
) -> None:
    """
    The tool, when to ask, and the ceilings, without a word that lets anything
    but the operator's approve start a session (S4), or offers the autonomous
    rung sreq-fix1b refuses whoever asks.
    """
    told = _told(_request_section(lead_briefing(FEATURE, policy)))
    for said in (
        "request_session(task, reason) asks the operator to start a new session",
        "Give branch to start it in a new git worktree on that branch",
        "made from your own checkout or from the checkout named as repo",
        "of a directory in a git checkout (the worktree is made from that checkout's top "
        "level, not from the subdirectory)",
        "or give directory, the absolute path of an existing directory, to start it in "
        "place there with no worktree or branch, and then none of branch, base or repo",
        "template, model, effort, policy and links are optional",
        "independent of this session's",
        "in another repository",
        "the size of a lead's work rather than a worker's task",
        "Nothing but the operator's approve starts a session",
        "make no request pre-approved",
        "a batch approve never sends a request",
        "may be asked for at any rung, autonomous included",
        "Like every session, it is contained when its rung is autonomous and at no "
        "other, whatever your own is.",
        "to a lead over its link, or to the operator as a command request",
        "It has no grants",
        "no more sub-agents than you may",
        "The checkout or directory is read when the operator presses approve: before that the "
        "park checks just that a named path is a directory, and the operator's own edit of "
        "repo or directory on the row reads it too",
        "When that read is clean the session starts in the same press, as New Task would "
        "start it",
        "Some reads bring the row back for a second press instead: paths under .claude/ to "
        "warn of; for a worktree, uncommitted changes to tracked files in the checkout; and "
        "a read that failed (what is under .claude/, or whether there are uncommitted changes)",
        "A checkout whose own git config includes other files is not read guarded: the first "
        "press finds the include and stops, the second reads the checkout as New Task does and "
        "starts the session if that read is clean, and a warning on it brings the row back "
        "for a third press",
        "Expect a second press, and do not take it for a refusal",
        "A checkout that cannot be read at all (not a git checkout, base not a commit, a "
        "worktree git has registered on the branch or at its path) is held on the row with "
        "nothing to approve: ask again. For a registered worktree, the row also offers the "
        "operator the same request on another branch name. A branch that exists with no "
        "worktree on it, or a directory at "
        "its path that git does not list, is not seen by that read: the launch refuses it, as "
        "New Task does, and the request ends. Ask again with another branch",
        "A worktree starts from the checkout's HEAD, or from base (a branch, tag or commit in "
        "that checkout, to stack on another session's branch), as that press read it. If that "
        "ref has moved since, the launch is refused and the request ends: ask again",
        "Where the row listed any, approve launches past them, and past any made after that "
        "press too. Where the press read none, a change made after it ends the request: "
        "commit or stash, and ask again. Where the press could not read them, the launch "
        "reads them once more: changes found end the request the same way, and if it cannot "
        "read them either the session starts",
    ):
        assert said in told, said
    sentences = [
        s for s in re.split(r"(?<=[.:;])\s", told) if "pre-approved" in s or "starts a session" in s
    ]
    assert len(sentences) >= 2
    for sentence in sentences:
        assert re.search(r"\b(never|nothing|not|no)\b", sentence.lower()), sentence


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
def test_the_brief_leads_with_the_work_and_the_steward_route_is_only_recommended(
    policy: Policy,
) -> None:
    """
    S14 and S17: the route through a repository's lead is recommended and
    framing only. The briefing says nothing checks who asks and that a direct
    request is not refused, and names no role the code would have to know.
    """
    told = _told(_request_section(lead_briefing(FEATURE, policy)))
    for said in (
        "Lead the brief with the work",
        "task is the new session's first message and its whole brief",
        "nothing is put on its board for it",
        "Open with the work it is to put on its board",
        "recommended, not required",
        "send_to_peer(..., write_request) with the brief as its text",
        "the brief as task byte for byte",
        "Nothing checks who asks",
        "a direct request is not refused for being direct",
    ):
        assert said in told, said
    assert "steward" not in told.lower()


def test_a_refused_request_is_reported_in_the_words_the_gate_refuses_it_in() -> None:
    """
    The S5 advice. The briefing and driver._no_launch_reason both send the
    requester to its result with the session it would have asked for, so a lead
    reads the same instruction before the call and after the refusal.
    """
    from types import SimpleNamespace

    from pptmstr import driver

    refusals = [
        driver.AgentSession._no_launch_reason(
            SimpleNamespace(_policy_for=lambda _agent, p=policy: p, interactive=interactive),  # type: ignore[arg-type]
            None,
        )
        for policy, interactive in ((Policy.AUTONOMOUS, True), (Policy.STRICT, False))
    ]
    for said in ("its branch, its task and why", "the operator can start it from New Task"):
        for refusal in refusals:
            assert refusal is not None and said in " ".join(refusal.split()), said
        for policy in Policy:
            assert said in _told(_request_section(lead_briefing(FEATURE, policy))), said
    attended = _told(_request_section(lead_briefing(FEATURE)))
    assert "When a request is refused, say so in your result" in attended
    assert "with the refusal in its own words" in attended
    assert "Where nobody attends this session it is refused at once" in attended


@pytest.mark.parametrize("contained", [False, True])
def test_an_unattended_lead_is_told_not_to_ask_and_not_how_to(contained: bool) -> None:
    """
    Under AUTONOMOUS the gate refuses the call before anyone sees it, and the
    handler refuses an AUTONOMOUS requester (sreq-fix1b), so the lead is told
    not to call it rather than how to fill it in.
    """
    told = _told(_request_section(lead_briefing(FEATURE, Policy.AUTONOMOUS, contained)))
    assert "in this session it is refused at once" in told
    assert "Do not call it" in told
    assert "request_session(" not in told
    assert "Ask through the lead" not in told
    assert "pre-approved" not in told


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_session_not_from_a_request_is_told_how_to_ask_and_to_make_no_check_in(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    S18's check-in is for a session a request started. Anyone else that starts
    with a link -- New Task, a link made after launch -- is told how to ask and
    to expect the check-in from a session it asked for, and is not told to make
    one: the brief it started from is the operator's.
    """
    briefing = lead_briefing(template, policy, contained)
    assert templates.REQUESTED_SESSION_HEADING not in briefing
    told = _told(_request_section(briefing))
    for said in (
        "Expect a check-in from a session you asked for",
        "it sends its first message on its link to you",
        "if none has arrived by then, ask for it on the link with needs_answer=true",
        "A session with no link to you cannot check in",
    ):
        assert said in told, said
    for absent in ("Check in on your link first", "start no workers", "You cannot request"):
        assert absent not in told, absent


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [SOLO, FEATURE, RESEARCH])
def test_a_requested_session_is_told_it_cannot_ask_and_checks_in_on_its_link(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    Requests are one deep (sreq-untrusted): the gate refuses a requested
    session's request_session in launchrequest.FROM_A_REQUESTED_SESSION's words
    whatever its rung, so it is taught no way to ask, only where to ask instead,
    and it is the session S18's check-in is for: a status line by default,
    confirm-first only when the brief asks.
    """
    from pptmstr import launchrequest

    briefing = lead_briefing(template, policy, contained, from_request=True)
    assert templates.SESSION_REQUEST_HEADING not in briefing
    assert briefing.count(templates.REQUESTED_SESSION_HEADING) == 1
    if template.roles:
        assert (
            briefing.index("## Linked sessions")
            < briefing.index(templates.REQUESTED_SESSION_HEADING)
            < briefing.index("## Your job")
        )
    told = _told(_request_section(briefing, from_request=True))
    for said in (
        "You cannot request a session",
        "A session started from a request may not request another",
        "ask the lead that requested this session to request it, over your link to it",
        "acknowledge the brief, say what you boarded, and ask your questions",
        "of each live link read_links() shows",
        "By default it is a status line, send_to_peer(..., quiet=true), and you carry on",
        "If the brief asks you to confirm first",
        "start no workers until the answer comes",
        "With no live link there is nobody to check in with: say so in your result",
    ):
        assert said in told, said
    for absent in (
        "request_session(",
        "Ask through the lead",
        "Expect a check-in",
        "When a request is refused",
        "pre-approved",
    ):
        assert absent not in told, absent
    # The refusal sends the lead where the briefing does.
    refusal = _told(launchrequest.FROM_A_REQUESTED_SESSION)
    assert "cannot request another session" in refusal
    for both in (refusal, told):
        assert "over your link to it if you have one" in both, both
    # The confirm-first wait is conditional on the brief and on nothing else.
    (waits,) = [s for s in re.split(r"(?<=[.:;])\s", told) if "start no workers" in s]
    assert waits.startswith("If the brief asks you to confirm first")


@pytest.mark.parametrize("policy", [Policy.STRICT, Policy.PERMISSIVE])
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_asking_with_another_leads_brief_is_told_to_name_the_authors_link(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    sreq-4b: an omitted links is one link to the requester, and no code knows
    which link carried a brief (S17), so the steward route reaches the author
    only when the asking lead names its link to the author itself. The briefing
    and the tool's description say the same, and name the same @self.
    """
    from pptmstr import bus, launchrequest

    told = _told(_request_section(lead_briefing(template, policy)))
    for said in (
        "Omitted, it is linked to you; [] links it to nobody",
        "Each entry names a live link of yours, whose other lead is linked",
        f"or is {launchrequest.SELF} for you",
        "pptmstr names the new links",
        "When you ask with a brief another lead sent you, name your link to that lead in links "
        "and no other",
        "the new session is linked to you and not to the brief's author",
        # D7 (relayed): the author's link alone, and the asker's own when asked.
        f"Add {launchrequest.SELF} when that lead or the operator asks for a link to you, "
        "and not otherwise",
    ):
        assert said in told, said
    (tool,) = [spec for spec in bus.TOOLS if spec.name == "request_session"]
    links = _told(tool.schema["properties"]["links"]["description"])
    assert "name your link to that lead" in links
    assert launchrequest.SELF in links
    assert "not to the brief's author" in links


def test_the_session_briefs_its_lead_by_whether_a_request_started_it() -> None:
    """
    driver.AgentSession builds the briefing, and the one record it has of having
    come from a request is request_refusal, which app._start_launch sets exactly
    when LaunchSpec.from_request is.
    """
    from pptmstr import launchrequest
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    for template in (SOLO, FEATURE):
        session = AgentSession(Bridge(), task="t", template=template)
        prompt = str(session._system_prompt())
        assert (templates.SESSION_REQUEST_HEADING in prompt) is bool(template.roles)
        assert templates.REQUESTED_SESSION_HEADING not in prompt
        session.request_refusal = launchrequest.FROM_A_REQUESTED_SESSION
        prompt = str(session._system_prompt())
        assert templates.REQUESTED_SESSION_HEADING in prompt
        assert templates.SESSION_REQUEST_HEADING not in prompt


def test_a_requested_solo_launch_appends_its_section_and_what_the_pane_draws() -> None:
    """
    The append a requested solo session is started with is its section, then
    the fence text when something draws, and nothing else.
    """
    from pptmstr import launchrequest
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.figures import fences

    session = AgentSession(Bridge(), task="t")
    session.request_refusal = launchrequest.FROM_A_REQUESTED_SESSION
    section = lead_briefing(SOLO, session.policy, session.contained, from_request=True)
    append = "\n\n".join(text for text in (section, fences.session_prompt()) if text)
    assert section.startswith(templates.REQUESTED_SESSION_HEADING)
    assert session._system_prompt() == {"type": "preset", "preset": "claude_code", "append": append}


# -- cf-seed2: brief B, the operator's direction 2, and the rung rule as built ---------
# planning/2026-11-24-a-lead-proposes-a-session.md S14, S17, S19 and K3.


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_is_told_a_linked_peer_may_have_no_sandbox(policy: Policy, contained: bool) -> None:
    """
    On send_to_peer, so a lead with no briefing reads it on the tool: a peer's
    boundary is read from read_links, and no step is promised denied.
    """
    from pptmstr import bus

    (rule,) = [rule for rule in LINK_RULES if "may have no sandbox" in rule.lines[0]]
    assert rule.tool == "send_to_peer"
    told = _told(_links_section(lead_briefing(FEATURE, policy, contained)))
    described = _told({spec.name: spec for spec in bus.TOOLS}["send_to_peer"].description)
    for said in (
        "A linked lead may have no sandbox",
        "read_links says whether each peer is contained",
        "bounded by its gate and the operator's approvals, not by a directory",
        "send the exact command, the state to re-check before running it, what it "
        "writes and how to undo it, and ask it to read the result back",
        "Never tell a peer a step will be denied: your sandbox is not its sandbox",
    ):
        assert said in told, said
        assert said in described, said


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_unattended_is_the_rows_and_not_the_conversation(template: WorkTemplate) -> None:
    told = _told(_unattended_block(lead_briefing(template, Policy.AUTONOMOUS, True)))
    for said in (
        "Unattended means nobody answers this session's decision and command rows in the pane",
        "It does not mean nobody is in the conversation",
        "when the operator writes to you, scope and priority are theirs, so ask in your reply",
        f"What goes ahead without an answer, and what does not, is the "
        f"{templates.GOING_AHEAD_SKILL} skill's rule",
        "The lead loads the skill, and a worker's bound is the task it claimed",
    ):
        assert said in told, said
    for policy in (Policy.STRICT, Policy.PERMISSIVE):
        assert "It does not mean nobody is in the conversation" not in lead_briefing(
            template, policy
        )


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_research_is_not_board_work_and_the_cap_is_not_guessed(
    policy: Policy, contained: bool
) -> None:
    """
    A caller that does not hand lead_briefing the cap is told the briefing does
    not state it, rather than a number that may be wrong.
    """
    told = _team_section(lead_briefing(FEATURE, policy, contained))
    for said in _RESEARCH_SAID + (
        "the operator's sub-agent cap for this session, which this briefing does not state",
        "a spawn refused at the cap is told the number",
    ):
        assert said in told, said
    assert not re.search(r"cap (is|of) \d", told)


_RESEARCH_SAID = (
    "Research is not board work",
    "Reading and reporting that writes no file goes to an agent whose tools read "
    "and do not write, started directly with no task declared for it",
    "the board is for work that writes files",
)


def _team_section(briefing: str) -> str:
    return _told(briefing.split("## How the team coordinates", 1)[1].split("\n## ", 1)[0])


@pytest.mark.parametrize(
    ("cap", "said"),
    [
        (8, "is 8: at most 8 agents run at once"),
        (3, "is 3: at most 3 agents run at once"),
        (1, "is 1: at most 1 agent runs at once"),
    ],
)
@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_handed_the_cap_is_told_the_number(policy: Policy, cap: int, said: str) -> None:
    told = _team_section(lead_briefing(FEATURE, policy, subagent_cap=cap))
    for each in _RESEARCH_SAID + (
        f"The operator's sub-agent cap for this session {said}",
        "a spawn refused at the cap is told so, and the same spawn succeeds once a "
        "running agent finishes",
    ):
        assert each in told, each
    assert "does not state" not in told


def test_a_cap_of_zero_is_not_told_a_refused_spawn_will_succeed() -> None:
    """
    0 is a session that may not spawn at all (app._start_launch tests the spec's
    cap against None so it survives), and no agent finishing will admit one.
    """
    told = _team_section(lead_briefing(FEATURE, subagent_cap=0))
    assert "The operator's sub-agent cap for this session is 0: no agent may be started" in told
    assert "every spawn is refused" in told
    assert "succeeds once" not in told


_SPAWN_ADVICE = (
    "Use the Agent tool",
    "start an agent in that role",
    "run one worker per independent task",
    "Start those workers together",
    "start the roles in this order",
    "let them claim it rather than assigning it by hand",
    "then start the workers the board needs",
    "let the workers work",
    "Do not implement the task yourself",
    "goes to an agent whose tools read and do not write",
    "the same spawn succeeds once a running agent finishes",
)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_at_cap_zero_is_told_to_do_the_work_and_not_to_start_agents(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    Every spawn of a cap-0 session is refused, so an instruction to start, wait
    on or hand work to an agent is one it cannot follow. Each is replaced by its
    do-it-yourself form, under every rung -- the unattended block's capacity
    paragraph included.
    """
    told = _told(lead_briefing(template, policy, contained, subagent_cap=0))
    for said in _SPAWN_ADVICE:
        assert said not in told, said
    assert "subagent_cap bounds how many agents run at once" not in told
    for said in (
        "This session may not start agents; do the work yourself",
        "claim the board's tasks with claim_task and finish each with complete_task",
        "Reading and reporting that writes no file needs no task declared for it",
        "With no workers to claim them, you claim each task yourself",
        "then claim them and do them yourself, one at a time: this session may not " "start agents",
    ):
        assert said in told, said


@pytest.mark.parametrize("cap", [None, 1, 8])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_that_may_spawn_keeps_every_spawning_instruction(
    policy: Policy, cap: int | None
) -> None:
    told = _told(lead_briefing(FEATURE, policy, subagent_cap=cap))
    for said in _SPAWN_ADVICE:
        assert said in told, said
    assert "may not start agents" not in told
    # The capacity paragraph is said under AUTONOMOUS, and only there.
    capacity = "subagent_cap bounds how many agents run at once" in told
    assert capacity is (policy is Policy.AUTONOMOUS)


def test_an_ordinary_solo_session_is_handed_nothing_more_with_a_cap() -> None:
    assert lead_briefing(SOLO, subagent_cap=5) == lead_briefing(SOLO)


@pytest.mark.parametrize("cap", [0, 2, 8])
def test_the_session_states_the_cap_its_spawn_refusal_enforces(cap: int) -> None:
    """
    driver.AgentSession hands the briefing the attribute _at_cap_reason and the
    spawn check read, so the number the lead is told is the one it is held to.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    session = AgentSession(Bridge(), task="t", template=FEATURE, subagent_cap=cap)
    system = session._system_prompt()
    assert system is not None and system["type"] == "preset"
    prompt = _told(str(system["append"]))
    assert f"sub-agent cap for this session is {cap}:" in prompt
    assert f"its cap is {cap}," in session._at_cap_reason()


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_every_lead_that_may_ask_is_told_how_to_start_a_lead_on_another_repository(
    policy: Policy, contained: bool
) -> None:
    told = _told(_request_section(lead_briefing(FEATURE, policy, contained)))
    for said in (
        "Starting a lead on another repository",
        "Write the brief to a file in your directory first, so it outlives the request",
        "Do not create the worktree or its branch first: pptmstr places the worktree, "
        "and a branch that already exists refuses the launch",
        "check that a fresh checkout builds offline",
        "dependency fetches, git-ignored files the build needs (env files, a virtualenv, "
        "assets) and container mounts",
        "pptmstr copies nothing into the new worktree",
        "setting that up is the new session's first work",
        "A worktree of your own is yours to make, inside your directory",
        "Run parallel features as worktrees under <repo>/.worktrees/, each on its own "
        "branch with its own pull request, made by your own git; pptmstr runs no git for it",
        "Load the pptmstr:pptmstr-worktrees skill before you make any: it says how to keep "
        "them out of git and out of the paths the build and the linters scan",
        "A separate session in a worktree pptmstr places is what request_session is for",
    ):
        assert said in told, said
    if policy is Policy.AUTONOMOUS:
        assert "Do not call it" in told
        assert (
            "send it as a write request to a lead on your links whose session is attended, "
            "and ask it to request the session with repo set to that repository's top level"
        ) in told
    else:
        assert "Then ask with repo set to that repository's top level" in told


@pytest.mark.parametrize("policy", list(Policy))
def test_a_contained_requested_session_is_told_where_a_denied_step_goes(
    policy: Policy,
) -> None:
    """
    request_command is on a contained session's server only, so it is named
    to a contained requested session and to no other.
    """
    said = "A step your sandbox denies goes over your link or to the operator"
    for template in (SOLO, FEATURE):
        contained = _told(lead_briefing(template, policy, True, from_request=True))
        assert said in contained and "ask the operator with request_command" in contained
        uncontained = lead_briefing(template, policy, False, from_request=True)
        assert said not in _told(uncontained) and "request_command" not in uncontained


@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_no_briefing_names_a_role_the_code_would_have_to_check(
    policy: Policy, contained: bool, from_request: bool
) -> None:
    """
    S17: the steward and the coordinator are framing. A peer is chosen by what
    read_links shows of it -- attended, contained -- and never by a role name.
    The one coordinator in the text is the rule that a coordinator's say-so
    approves nothing.
    """
    for template in (SOLO, FEATURE, RESEARCH):
        briefing = lead_briefing(template, policy, contained, from_request=from_request)
        lowered = " ".join(briefing.lower().split())
        assert "steward" not in lowered
        named = re.findall(r"\bcoordinator\S*", lowered)
        assert set(named) <= {"coordinator's"}, named
        assert lowered.count("coordinator") == lowered.count("a coordinator's say-so")


# -- worktrees and the final check ------------------------------------------------


@pytest.mark.parametrize("cap", [None, 0, 1, 8])
@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_every_skill_a_briefing_names_is_one_this_build_ships(
    policy: Policy, contained: bool, from_request: bool, cap: int | None
) -> None:
    """
    A skill named and not shipped is a Skill call that loads nothing, and one
    shipped but missing from plugins.SKILLS parks for approval on every rung.
    """
    from pptmstr import plugins

    for template in (SOLO, FEATURE, RESEARCH):
        briefing = lead_briefing(
            template, policy, contained, from_request=from_request, subagent_cap=cap
        )
        named = set(re.findall(rf"\b{plugins.NAME}:[\w-]+", briefing))
        assert named <= plugins.SKILLS, named


@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_team_lead_is_told_to_load_the_worktrees_skill_before_making_one(
    template: WorkTemplate, policy: Policy, contained: bool, from_request: bool
) -> None:
    """
    The skill is found by its description alone unless the briefing names it,
    and it carries what the briefing no longer says: the exclude file and the
    scan-path check. A requested team lead may make worktrees in its own sandbox
    as much as any other, so it is told too, once, before its job.
    """
    briefing = lead_briefing(template, policy, contained, from_request=from_request)
    told = _told(briefing)
    load = f"Load the {templates.WORKTREES_SKILL} skill before you make any"
    assert told.count(load) == 1
    assert "worktrees under <repo>/.worktrees/" in told
    assert "each on its own branch with its own pull request" in told
    assert "info/exclude" not in told
    assert briefing.index(templates.WORKTREES_SKILL) < briefing.index("## Your job")


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_requested_team_lead_is_sent_up_its_link_for_a_separate_session(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    Its request_session is refused whatever its rung, so the worktree paragraph
    it is given does not name that tool as the route.
    """
    briefing = lead_briefing(template, policy, contained, from_request=True)
    told = _told(_request_section(briefing, from_request=True))
    assert "A worktree of your own is yours to make, inside your directory" in told
    assert (
        "A separate session in a worktree pptmstr places is asked of the lead that "
        "requested this session, as above."
    ) in told
    assert "request_session is for" not in told


@pytest.mark.parametrize("cap", [None, 0, 1])
@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_every_lead_is_told_when_to_load_the_going_ahead_skill(
    policy: Policy, contained: bool, from_request: bool, cap: int | None
) -> None:
    """
    skill-ahead: the operator's "into every lead as a built-in skill and
    invoked" (c-60da04d6d003), at the points the lead chose: launch, before a
    raise or a command request, and before every completion. Every mode, once.
    request_command is on a contained session's server only, so it is named to
    a contained lead and to no other. An ordinary solo session is told too
    (dq-56a9f1f7f574: "they all get the same brief").
    """
    for template in (SOLO, FEATURE, RESEARCH):
        briefing = lead_briefing(
            template, policy, contained, from_request=from_request, subagent_cap=cap
        )
        told = _told(briefing)
        asks = "raise_decision or request_command" if contained else "raise_decision"
        load = (
            f"Load the {templates.GOING_AHEAD_SKILL} skill when your session starts or "
            f"is resumed, before every {asks}, and before every complete_task you make."
        )
        assert told.count(load) == 1, (template.name, told)
        assert told.count(f"Load the {templates.GOING_AHEAD_SKILL} skill") == 1


def _going_ahead_paragraph(briefing: str) -> str:
    """
    The paragraph of ``briefing`` that opens with the load instruction, up to
    the next blank line or the end.
    """
    start = briefing.index(f"**Load the `{templates.GOING_AHEAD_SKILL}` skill")
    end = briefing.find("\n\n", start)
    return briefing[start:] if end == -1 else briefing[start:end]


@pytest.mark.parametrize("cap", [None, 0, 1])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_every_session_kind_gets_the_identical_going_ahead_paragraph(
    policy: Policy, contained: bool, cap: int | None
) -> None:
    """
    The operator, answering dq-56a9f1f7f574: "Let's just be consistent. Meaning
    they all get the same brief." An ordinary solo session, a requested solo
    lead and a team lead, requested or not, read the same paragraph byte for
    byte, whatever the mode. The one thing it varies on is ``contained``, which
    decides whether ``request_command`` is on the session's server at all.
    """
    want = "\n".join(templates._going_ahead_lines(contained))
    kinds = [
        (template, from_request)
        for template in (SOLO, FEATURE, RESEARCH)
        for from_request in (False, True)
    ]
    for template, from_request in kinds:
        briefing = lead_briefing(
            template, policy, contained, from_request=from_request, subagent_cap=cap
        )
        assert _going_ahead_paragraph(briefing) == want, (template.name, from_request)
        assert briefing.count(want) == 1, (template.name, from_request)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_no_prompt_keeps_the_settle_on_your_own_line(policy: Policy, contained: bool) -> None:
    """
    Risk 15 of the design record's C.4: the skill replaces the AUTONOMOUS line
    rather than sitting beside it, so no agent reads two wordings of one rule.
    """
    for template in (SOLO, FEATURE, RESEARCH):
        prompts = [lead_briefing(template, policy, contained)] + [
            worker_prompt(role, "/briefs/s1", policy, contained) for role in template.roles
        ]
        for prompt in prompts:
            assert "Settle on your own" not in _flat(prompt)
            assert "what would otherwise sit stopped" not in _flat(prompt)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_worker_is_not_told_to_load_a_skill_its_role_may_lack(
    policy: Policy, contained: bool
) -> None:
    """
    A worker's tools are its role's (a reviewer has no Skill), so the skill is
    the lead's to load. An unattended worker reads, in the shared block, that the
    rule exists and that its own bound is its claimed task.
    """
    for template in (FEATURE, RESEARCH):
        for role in template.roles:
            prompt = worker_prompt(role, "/briefs/s1", policy, contained)
            assert f"Load the {templates.GOING_AHEAD_SKILL}" not in _told(prompt)
            assert (templates.GOING_AHEAD_SKILL in prompt) is (policy is Policy.AUTONOMOUS)


def _raise_spellings(text: str) -> list[list[str]]:
    """
    Every ``raise_decision(...)`` spelling in ``text`` that lists parameters,
    as the names it lists. ``raise_decision(..., channel)`` names one parameter
    and elides the rest, and is not a signature.
    """
    found = re.findall(r"raise_decision\(([^)]*)\)", _told(text))
    return [
        [name.strip() for name in inside.split(",")]
        for inside in found
        if not inside.strip().startswith("...")
    ]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_every_raise_decision_spelling_names_the_required_fields(
    policy: Policy, contained: bool
) -> None:
    """
    A briefing that spells the call without a required field sends an agent to a
    refusal, so every spelling names every required field and nothing the schema
    does not hold.
    """
    from pptmstr import bus

    schema = bus.RAISE_DECISION.schema
    required = set(bus.RAISE_DECISION_REQUIRED)
    known = set(schema["properties"]) | {"..."}
    for template in (SOLO, FEATURE, RESEARCH):
        prompts = [lead_briefing(template, policy, contained)] + [
            worker_prompt(role, "/briefs/s1", policy, contained) for role in template.roles
        ]
        for prompt in prompts:
            spellings = _raise_spellings(prompt)
            assert spellings or template is SOLO, template.name
            for names in spellings:
                assert required <= set(names), (required - set(names), names)
                assert set(names) <= known, set(names) - known


def test_the_new_raise_fields_are_said_what_they_are_for() -> None:
    for prompt in (
        lead_briefing(FEATURE, Policy.STRICT),
        worker_prompt(FEATURE.roles[0], "/briefs/s1", Policy.STRICT),
    ):
        told = _told(prompt)
        assert "body is Markdown that says in plain words what is going on" in told
        assert "each option with what choosing it changes" in told
        assert "question is what you ask, in a sentence" in told
        assert "options are 2 to 4 short labels that become the operator's buttons" in told
        assert "sources name what it rests on that the operator may not have seen" in told


def _said_required(prompt: str) -> list[set[str]]:
    """
    Every set of fields a prompt says are required, one per sentence saying so.
    """
    found = re.findall(r"((?:`\w+`, )*`\w+` and `\w+`) are required", _flat(prompt))
    return [set(re.findall(r"`(\w+)`", names)) for names in found]


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_the_raise_field_line_names_exactly_the_required_fields(
    policy: Policy, contained: bool
) -> None:
    """
    skill-ahead2 item 3: "Those three and if_unanswered are required" left
    question and standing reading as optional. The line names every field the
    schema requires and no other.
    """
    from pptmstr import bus

    required = set(bus.RAISE_DECISION_REQUIRED)
    for prompt in (
        lead_briefing(FEATURE, policy, contained),
        worker_prompt(FEATURE.roles[0], "/briefs/s1", policy, contained),
    ):
        assert _said_required(prompt) == [required]
        assert "Those three" not in prompt


def test_sources_is_told_as_a_json_list_and_not_a_string() -> None:
    """
    reviewer-25: a model that sends the string "[]" is refused, since sources is
    read as a list (dq-fields2 owns the parser side), so the briefing says a
    JSON list.
    """
    for prompt in (
        lead_briefing(FEATURE, Policy.STRICT),
        worker_prompt(FEATURE.roles[0], "/briefs/s1", Policy.STRICT),
    ):
        told = _flat(prompt)
        assert 'as a JSON list: `[]` for nothing, and not the string `"[]"`' in told


_SETTLED = (
    "What is yours to settle is how to do work that is already approved, inside "
    "your worktree, in a way that can be undone"
)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_the_unattended_block_settles_only_what_is_already_approved(
    template: WorkTemplate, contained: bool
) -> None:
    """
    skill-ahead2 item 1 (risk 3, the design record's most serious): the block
    no longer hands the team "anything you would have asked an operator". It
    says what the going-ahead skill says, the lead's and the worker's alike:
    approved, local and undoable work is settled and recorded, and the rest is
    asked at once.
    """
    prompts = [lead_briefing(template, Policy.AUTONOMOUS, contained)] + [
        worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS, contained) for role in template.roles
    ]
    for prompt in prompts:
        told = _told(_unattended_block(prompt))
        assert "would have asked an operator is the team's to settle" not in told
        assert "where they are silent the team decides," not in told
        for said in (
            _SETTLED,
            "settle it, record the decision and the reason where the next reader will meet it",
            "Anything else, new behaviour above all, is asked at once with raise_decision",
            "and the work that waits on it waits while the rest goes on",
            "make it something that is yours to settle",
            "being on the board does not approve it",
            "where they are silent the team settles what is its to settle and asks the rest",
        ):
            assert said in told, said


def test_the_unattended_block_says_the_skills_rule_in_the_skills_words() -> None:
    """
    Risk 15: one wording, not two. Each clause the block bounds settling by is
    the skill's own.
    """
    from pptmstr import plugins

    skill = _told((plugins.root() / "skills" / "pptmstr-going-ahead" / "SKILL.md").read_text())
    block = _told(_unattended_block(lead_briefing(FEATURE, Policy.AUTONOMOUS)))
    for clause in (
        "already approved",
        "being on the board does not approve it",
        "inside your worktree",
        "can be undone",
        "asked at once",
    ):
        assert clause in block, clause
        assert clause in skill, clause


_OPERATOR_ONLY_DEFAULT = (
    "A decision the operator alone can take has no honest if_unanswered but this: "
    "it stays blocked, and nothing is done in its place."
)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_operator_only_decision_defaults_to_staying_blocked(
    template: WorkTemplate, contained: bool
) -> None:
    """
    skill-ahead3: "make it something that is the team's to settle" implied, and
    did not say, that an unanswered operator-only decision acts on nothing. It
    is said outright, once, beside the if_unanswered rule it bounds: the shared
    block, which a worker reads too and the skill does not reach.
    """
    from pptmstr import plugins

    prompts = [lead_briefing(template, Policy.AUTONOMOUS, contained)] + [
        worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS, contained) for role in template.roles
    ]
    for prompt in prompts:
        told = _told(prompt)
        assert told.count(_OPERATOR_ONLY_DEFAULT) == 1
        assert _OPERATOR_ONLY_DEFAULT in _told(_unattended_block(prompt))
        assert told.count("honest if_unanswered") == 1
    skill = _told((plugins.root() / "skills" / "pptmstr-going-ahead" / "SKILL.md").read_text())
    assert "if_unanswered" not in skill


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_told_to_wait_does_not_load_the_skill_and_go_ahead(
    policy: Policy, contained: bool
) -> None:
    """
    skill-ahead2 item 2: a narrowing restart says to make no calls and wait,
    and the load line said "when your session starts or is resumed". The load
    line excepts a session told to wait, as the restart's words say it.
    """
    told = _told(lead_briefing(FEATURE, policy, contained))
    assert (
        "Except when your session opens by telling you to wait, as a restart that "
        "narrowed its mode does: that is a hold, so load nothing, make no call and "
        "let nothing go ahead until the operator writes again."
    ) in told
    narrowed = templates.restart_lines(Policy.AUTONOMOUS, Policy.STRICT)[2]
    assert "wait for the operator's next message" in narrowed
    assert "make no calls" in narrowed


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_no_solo_lead_is_told_about_worktrees_of_its_own(policy: Policy, contained: bool) -> None:
    for from_request in (False, True):
        briefing = lead_briefing(SOLO, policy, contained, from_request=from_request)
        assert templates.WORKTREES_SKILL not in briefing
        assert ".worktrees/" not in briefing


_PER_WORKTREE = (
    'With worktrees, there is one check per worktree, declared with depends_on=["all-writers:'
    '.worktrees/<slug>/"] so it waits on every unfinished writer under that worktree and on '
    "no other, and is claimed after that worktree's writes stop. A check's result says "
    "what was run and what was not."
)


_GATE_ONCE = (
    "The full gate runs once, on the final tip after every write has stopped, and never "
    "per commit or on an intermediate state."
)


@pytest.mark.parametrize("cap", [None, 0, 1, 8])
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_the_full_gate_runs_once_on_the_final_tip_in_the_lead_and_worker_prompts(
    template: WorkTemplate, cap: int | None
) -> None:
    """
    The full gate is the terminal task's, run once after every write has stopped:
    a run per commit reads an intermediate state and holds the host for nothing.
    The lead is told it where it declares that task, and a worker where it is told
    how the tree-wide gate behaves while others write.
    """
    assert _GATE_ONCE in _told(lead_briefing(template, subagent_cap=cap))
    assert _GATE_ONCE in _told(worker_prompt(Role(name="w", description="d", prompt="p")))


@pytest.mark.parametrize("cap", [None, 1, 8])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_the_final_check_is_a_sub_agent_that_wrote_nothing_it_checks(
    template: WorkTemplate, policy: Policy, cap: int | None
) -> None:
    """
    The operator's rule (c-3b9b57a1bcbb): "Final checks are always a subagent".
    No role is named for who may not do it: the roles are the template's, and
    "wrote nothing in what it checks" holds whatever they are called.
    """
    told = _told(lead_briefing(template, policy, subagent_cap=cap))
    assert (
        "The final check is always done by a sub-agent that wrote nothing in what it checks, "
        "and never by you."
    ) in told
    assert _PER_WORKTREE in told
    assert "You do the final check yourself" not in told
    # The rule follows the gate paragraph it narrows.
    assert told.index("terminal task that greens the gate") < told.index(_PER_WORKTREE)


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_at_cap_zero_the_lead_does_the_final_check_and_is_not_told_otherwise(
    template: WorkTemplate, policy: Policy
) -> None:
    told = _told(lead_briefing(template, policy, subagent_cap=0))
    assert (
        "You do the final check yourself, since this session may not start agents, once "
        "every write it checks has stopped."
    ) in told
    assert _PER_WORKTREE in told
    assert "sub-agent that wrote nothing" not in told
    assert "never by you" not in told


def test_the_scoped_gate_the_briefing_teaches_is_the_one_the_board_parses() -> None:
    """
    The briefing's spelling is the skill's, and the board reads it as a gate on
    that worktree alone (wt-board).
    """
    from pptmstr.model import all_writers_scope

    word = re.search(r'depends_on=\["([^"]+)"\]', _PER_WORKTREE)
    assert word is not None
    assert all_writers_scope([word.group(1).replace("<slug>", "feat-a")]) == (
        True,
        (".worktrees/feat-a",),
    )


# -- what a lead checks before it promises, relays or asks (D1-D7, C4) -------------


def _practice(briefing: str) -> str:
    """The practice section of a briefing, or "" when it has none."""
    if templates.PRACTICE_HEADING not in briefing:
        return ""
    return briefing.split(templates.PRACTICE_HEADING, 1)[1].split("\n## ", 1)[0]


_PRACTICE_SAID = (
    # D1
    "Before a brief or a task counts on a commit, docker or the network, read the target "
    "repository's committed .claude/settings.json: a rule under permissions.ask or "
    "permissions.deny that matches is a refusal here, where the CLI asks nobody. The row "
    "of a request_session lists for the operator the paths under .claude/ its comparison "
    "found (in a worktree, those in the base that differ from the default branch plus "
    "every symlink and gitlink there; in place, everything under the directory's "
    ".claude/), and does not list the rules in them. It compares just that top-level "
    ".claude/, so an empty row does not clear the rest. You do not see that row, so read "
    "the rules yourself.",
    # D2, the brief's own example
    "A rule against commits in business hours is kept by waiting until after hours and "
    "committing with real timestamps; say that much whenever you hand a rule on.",
    # D3
    "find the evidence — the exact refusal text, the file, the log line — and offer the "
    "fallback known to work, such as starting the session from New Task, alongside any "
    "experiment.",
    # D4
    "Set it when you ask. Past it, ask again with needs_answer=true; if there is still no "
    "answer, tell the operator that session may be stuck.",
    # D5
    "[pptmstr gate] at its start: pptmstr's gate",
    "protected path: there is a Write, Edit, MultiEdit or NotebookEdit to a path the CLI "
    "protects, such as your .claude/, .git/, .mcp.json, .vscode/ or a shell or git "
    "dotfile, which the CLI would refuse anyway: the operator edits that file",
    "don't ask mode: the CLI's own check, which would have asked and which pptmstr runs "
    "asking nobody. A project permissions.ask rule reads this way: check the committed "
    "settings for it.",
    # C4
    "Before committing in it, run git config user.email. If it prints nothing, read "
    "user.name and user.email from a repository the operator already commits in and "
    "commit with git -c user.name=… -c user.email=… commit, which writes no config. If "
    "there is none, ask the operator.",
)

_SANDBOX_SAID = (
    "Read-only file system on a Bash write, or a <sandbox_violations> block naming a host: "
    "the sandbox around Bash."
)


@pytest.mark.parametrize("cap", [None, 0, 1])
@pytest.mark.parametrize("from_request", [False, True])
@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_every_team_lead_is_told_what_to_check_before_it_promises_relays_or_asks(
    template: WorkTemplate, policy: Policy, contained: bool, from_request: bool, cap: int | None
) -> None:
    briefing = lead_briefing(
        template, policy, contained, from_request=from_request, subagent_cap=cap
    )
    assert briefing.count(templates.PRACTICE_HEADING) == 1
    assert briefing.index(templates.PRACTICE_HEADING) < briefing.index("## Your job")
    told = _told(_practice(briefing))
    for said in _PRACTICE_SAID:
        assert said in told, said
    # The sandbox's text is told where there is a sandbox and nowhere else.
    assert (_SANDBOX_SAID in told) is contained


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_requested_solo_lead_is_told_the_practice_and_an_ordinary_one_is_not(
    policy: Policy, contained: bool
) -> None:
    requested = lead_briefing(SOLO, policy, contained, from_request=True)
    told = _told(_practice(requested))
    for said in _PRACTICE_SAID:
        assert said in told, said
    assert templates.PRACTICE_HEADING not in lead_briefing(SOLO, policy, contained)


@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_no_worker_is_told_the_leads_practice(template: WorkTemplate) -> None:
    for role in template.roles:
        for contained in (False, True):
            prompt = worker_prompt(role, "/briefs/s1", Policy.AUTONOMOUS, contained)
            assert templates.PRACTICE_HEADING not in prompt


def test_the_gate_refusal_mark_is_how_the_gate_starts_every_refusal() -> None:
    """
    The briefing names the mark rather than importing it (templates may not import
    driver); every refusal the gate writes goes through ``driver._deny``, which
    formats ``_DENIAL``.
    """
    from pptmstr import driver

    assert driver._DENIAL.startswith(templates.GATE_REFUSAL_MARK + " ")
    denied = driver._deny("Write", "because")
    reason = denied["hookSpecificOutput"]["permissionDecisionReason"]  # type: ignore[typeddict-item]
    assert reason.startswith(templates.GATE_REFUSAL_MARK)


@pytest.mark.parametrize(
    "target",
    [
        ".claude/settings.json",
        ".git/hooks/pre-commit",
        ".git/config",
        ".mcp.json",
        ".vscode/settings.json",
        ".bashrc",
    ],
)
@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_the_protected_path_mark_starts_the_gates_reason_for_each_path_it_names(
    tool: str, target: str, tmp_path: Path
) -> None:
    """
    The briefing says a write tool's target at a path the CLI protects reads as
    the gate's, with ``PROTECTED_PATH_REFUSAL_MARK`` below the line, for each
    path it gives as an example and for the three the CLI was measured refusing
    as "don't ask mode". Held to ``gate.classify.protected_path_written`` here.
    """
    from pptmstr.gate.classify import protected_path_written

    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    reason = protected_path_written(tool, {key: str(tmp_path / target)}, cwd=str(tmp_path))
    assert reason is not None and reason.startswith(templates.PROTECTED_PATH_REFUSAL_MARK + " ")


def test_the_cli_is_run_asking_nobody_as_the_briefing_says() -> None:
    """
    "don't ask mode" is told as the CLI's check run asking nobody, which is true
    while sessions launch under dontAsk: a team session and a solo one here.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    for template in (SOLO, FEATURE):
        options = AgentSession(Bridge(), task="t", template=template)._options()
        assert options.permission_mode == "dontAsk"


def test_needs_answer_is_an_argument_of_the_peer_tool_the_briefing_means() -> None:
    from pptmstr import bus

    (tool,) = [spec for spec in bus.TOOLS if spec.name == "send_to_peer"]
    assert "needs_answer" in tool.schema["properties"]


def test_a_commit_with_a_copied_identity_writes_no_config(tmp_path: Path) -> None:
    """
    C4: a repository made with git init has no identity of its own, and the
    commit the briefing teaches is authored by the copied one without a config
    write -- the write a sandbox refuses at the paths it has been tried.
    """
    git_env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        "LC_ALL": "C",
        "HOME": str(tmp_path),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            env=git_env,
            check=check,
        )

    repo = tmp_path / "made"
    repo.mkdir()
    git("init", "-q")
    config = (repo / ".git" / "config").read_bytes()
    unset = git("config", "user.email", check=False)
    assert unset.returncode != 0 and unset.stdout == ""

    git(
        "-c",
        "user.name=Op",
        "-c",
        "user.email=op@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "first",
    )
    assert git("log", "-1", "--format=%an <%ae>").stdout.strip() == "Op <op@example.invalid>"
    assert (repo / ".git" / "config").read_bytes() == config


def test_a_research_lead_states_the_decision_and_its_skeptic_attacks_the_framing() -> None:
    """D6 (relayed): said in the research template's own roles, whose names it owns."""
    assert (
        "Start by stating the decision the research informs, and put it in every line of "
        "enquiry's detail"
    ) in _told(RESEARCH.lead_prompt)
    skeptic = RESEARCH.role("skeptic")
    assert skeptic is not None
    assert (
        "Attack the framing as well as the citations: does the question investigated bear on "
        "the decision the lead stated, or answer one nobody asked?"
    ) in _told(skeptic.prompt)


_GATE_COMMAND = "The sandbox is not CI, so the final gate includes one reviewed request_command."


@pytest.mark.parametrize("cap", [None, 0, 8])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_contained_lead_is_told_the_final_gate_includes_one_reviewed_command(
    template: WorkTemplate, policy: Policy, cap: int | None
) -> None:
    """
    The terminal gate task and ``request_command`` are briefed apart; a contained
    lead is told how they meet (dq-b7f672b26cd2): one reviewed command, asked before
    "ready", for what the sandbox cannot run, its results and what was skipped in
    the handover. It follows the final-check paragraph it extends.
    """
    told = _told(lead_briefing(template, policy, contained=True, subagent_cap=cap))
    assert _GATE_COMMAND in told
    for said in (
        "a fresh install with network access on a clean copy of the final tip",
        "the display tests under a virtual display",
        "It writes nothing but logs under the worktree or $TMPDIR, and states its undo.",
        'the handover says "not run" plainly',
        "compare the versions it installed with the local environment line by line",
        'Never write "ruled out" without the version',
    ):
        assert said in told
    assert told.index(_PER_WORKTREE) < told.index(_GATE_COMMAND)


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_an_uncontained_lead_is_told_nothing_of_the_gate_command(
    template: WorkTemplate, policy: Policy
) -> None:
    """
    Its prompt never names ``request_command``, so it is not told the gate
    includes one; the paragraph is the only difference containment makes here.
    """
    told = _told(lead_briefing(template, policy))
    assert "The sandbox is not CI" not in told
    assert "ruled out" not in told
    contained = lead_briefing(template, policy, contained=True)
    assert "The sandbox is not CI" in _told(contained)


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("template", [FEATURE, RESEARCH])
def test_a_lead_dry_runs_every_writing_task_and_checks_the_width_before_fanning_out(
    template: WorkTemplate, policy: Policy, contained: bool
) -> None:
    """
    The operator's rule (dq-dd3551a284bb): every task that writes is dry-run before
    it is declared, the lead reads ``ready()`` once they are declared and re-splits
    when it is narrower than the work, and the workers for every claimable task
    start in one message. The old wording dry-ran only a task whose ``touches``
    might overlap, which left the lead to guess which those were.
    """
    told = _told(lead_briefing(template, policy, contained))
    for said in (
        "Dry-run every task that writes before you declare it. If the dry run adds a "
        "dependency you did not intend, narrow the touches or split the task until it "
        "can be claimed at once",
        "dry-run each task that writes before you declare it, and put them on the board. "
        "Read ready() once they are declared: if it shows fewer claimable tasks than the "
        "work allows, re-split them or say in one line why they cannot be split",
        "start the workers the board needs — one per independent task, not one per role — "
        "all in the same message, up to the cap",
    ):
        assert said in told, said
    assert "Dry-run a task whose touches may overlap" not in told


@pytest.mark.parametrize("contained", [False, True])
@pytest.mark.parametrize("policy", list(Policy))
def test_a_lead_at_cap_zero_still_dry_runs_and_names_touches_but_starts_no_one(
    policy: Policy, contained: bool
) -> None:
    told = _told(lead_briefing(FEATURE, policy, contained, subagent_cap=0))
    assert (
        "dry-run each task that writes before you declare it, and put them on the board, "
        "naming touches on every task, then claim them and do them yourself, one at a "
        "time: this session may not start agents"
    ) in told
    assert "Read ready() once they are declared" not in told
    assert "all in the same message" not in told
