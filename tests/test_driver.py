"""
Driver translation: SDK messages in, intents and transcript writes out.

Exercised with real SDK message objects but no subprocess. The translation is where
the store's honesty under streaming is decided, and it is worth being able to test
that without spending tokens or waiting on a CLI.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import itertools
import json
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeSDKClient,
    RateLimitEvent,
    RateLimitInfo,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import (
    HookInput,
    HookJSONOutput,
    PostToolUseFailureHookInput,
    PostToolUseHookInput,
    PreToolUseHookInput,
    PreToolUseHookSpecificOutput,
    SubagentStartHookInput,
    SubagentStopHookInput,
)

from pptmstr.bridge import Bridge
from pptmstr.command import Command, CommandState, Withdrawn
from pptmstr.driver import (
    LIMIT_RETRY_NOTICE,
    AgentSession,
    Sent,
    Translator,
    UncontainedAutonomy,
    WidenedWhileRunning,
    _tool_topic,
)
from pptmstr.gate.policy import Disposition, Policy, requires_containment
from pptmstr.gate.sandbox import is_contained
from pptmstr.grant import Grant
from pptmstr.intents import (
    AgentFinished,
    AgentSpawned,
    CommandRequested,
    CompactionObserved,
    DecisionRaised,
    Intent,
    ModelReported,
    StateChanged,
    SubagentDelivered,
    SubagentProgress,
    TopicChanged,
    UsageAccrued,
)
from pptmstr.model import (
    AWAITING_TOPIC,
    INTERRUPTED_TOPIC,
    SUPERVISING_TOPIC,
    AgentRecord,
    AgentState,
    LaunchSpec,
    NodeId,
    QuestionPending,
    SessionFailed,
    Snapshot,
)
from pptmstr.pool import SessionPool
from pptmstr.store import Store
from pptmstr.templates import Role, WorkTemplate
from pptmstr.transcript import SegmentKind, Transcript
from pptmstr.ui.command_view import row_state
from pptmstr.ui.decision_view import outcome_label
from tests.conftest import flag_value, flag_values, has_flag, without_flag
from tests.test_gate import CTX, specific_of
from tests.test_store import _decision as _raised
from tests.test_store import spawn

NODE: NodeId = ("sess-1", None)

# Settings that enable a sandbox the CLI refuses to run without, and nothing else:
# the least a string must say to count as contained (`gate.sandbox.is_contained`).
SANDBOX = '{"sandbox": {"enabled": true, "failIfUnavailable": true}}'


def make() -> tuple[Translator, Transcript]:
    transcript = Transcript()
    return Translator(NODE, transcript), transcript


def result(**kwargs: object) -> ResultMessage:
    base: dict[str, object] = {
        "subtype": "success",
        "duration_ms": 10,
        "duration_api_ms": 8,
        "is_error": False,
        "num_turns": 1,
        "session_id": "sess-1",
    }
    base.update(kwargs)
    return ResultMessage(**base)  # type: ignore[arg-type]


# -- topics --------------------------------------------------------------------


def test_topic_names_the_salient_argument() -> None:
    assert _tool_topic("Read", {"file_path": "/tmp/x.py"}) == "read /tmp/x.py"
    assert _tool_topic("Bash", {"command": "pytest -q"}) == "bash pytest -q"


def test_topic_truncates_rather_than_overflowing_the_column() -> None:
    topic = _tool_topic("Bash", {"command": "x" * 200})
    assert len(topic) <= 55
    assert topic.endswith("...")


def test_topic_falls_back_to_the_tool_name() -> None:
    assert _tool_topic("MysteryTool", {}) == "mysterytool"


def test_topic_prefers_the_subject_over_the_longer_description() -> None:
    """TaskCreate carries both; the subject is the one written to be read."""
    topic = _tool_topic(
        "TaskCreate",
        {
            "subject": "Add subtract function to calc.py",
            "description": "Add a subtract(a, b) function matching the style of add.",
        },
    )
    assert topic == "taskcreate Add subtract function to calc.py"


# -- the agent's own task list -------------------------------------------------


def create_task(tr: Translator, tool_use_id: str, task_id: str, subject: str) -> None:
    """
    The two halves of a TaskCreate.

    The call carries the subject and no id; the result carries the id the CLI
    assigned. Neither alone is enough to name a later status change.
    """
    tr.handle(
        AssistantMessage(
            content=[ToolUseBlock(id=tool_use_id, name="TaskCreate", input={"subject": subject})],
            model="m",
        )
    )
    tr.handle(
        UserMessage(
            content=[
                ToolResultBlock(
                    tool_use_id=tool_use_id,
                    content=f"Task #{task_id} created successfully: {subject}",
                )
            ]
        )
    )


def update_task(tr: Translator, **args: object) -> str:
    intents = tr.handle(
        AssistantMessage(
            content=[ToolUseBlock(id="u", name="TaskUpdate", input=dict(args))], model="m"
        )
    )
    state = next(i for i in intents if isinstance(i, StateChanged))
    return state.topic or ""


def test_task_update_names_the_work_rather_than_the_mechanism() -> None:
    """
    The whole point: "taskupdate" describes the call, not what the agent is doing.

    A status change is the one moment the agent states its intent outright, so it
    must not be the least informative topic in the stream.
    """
    tr, _ = make()
    create_task(tr, "t1", "1", "Add subtract function to calc.py")
    assert update_task(tr, taskId="1", status="in_progress") == "Add subtract function to calc.py"


def test_a_finished_item_does_not_read_as_work_in_progress() -> None:
    tr, _ = make()
    create_task(tr, "t1", "3", "Write test file for calc.py")
    assert update_task(tr, taskId="3", status="completed") == (
        "completed: Write test file for calc.py"
    )


def test_the_right_subject_is_picked_out_of_several() -> None:
    tr, _ = make()
    create_task(tr, "t1", "1", "Add subtract function")
    create_task(tr, "t2", "2", "Add multiply function")
    create_task(tr, "t3", "3", "Write the tests")
    assert update_task(tr, taskId="2", status="in_progress") == "Add multiply function"


def test_an_update_may_rename_the_item_it_moves() -> None:
    tr, _ = make()
    create_task(tr, "t1", "1", "Write the tests")
    assert update_task(tr, taskId="1", subject="Write the tests and run them") == (
        "Write the tests and run them"
    )
    # The rename sticks: a later status-only update uses the newer subject.
    assert update_task(tr, taskId="1", status="completed") == (
        "completed: Write the tests and run them"
    )


def test_an_id_from_before_we_attached_still_says_something() -> None:
    """A resumed session has tasks this translator never saw created."""
    tr, _ = make()
    assert update_task(tr, taskId="7", status="in_progress") == "task 7"


def test_a_failed_create_binds_nothing() -> None:
    """Binding an id to a task that was never created would misname a later update."""
    tr, _ = make()
    tr.handle(
        AssistantMessage(
            content=[ToolUseBlock(id="t1", name="TaskCreate", input={"subject": "Never happened"})],
            model="m",
        )
    )
    tr.handle(
        UserMessage(
            content=[ToolResultBlock(tool_use_id="t1", content="Task #1 failed", is_error=True)]
        )
    )
    assert update_task(tr, taskId="1", status="in_progress") == "task 1"


def test_a_numeric_task_id_joins_the_same_way() -> None:
    """The tool schema is the CLI's to change; an integer id must not break the join."""
    tr, _ = make()
    create_task(tr, "t1", "4", "Run tests to verify")
    assert update_task(tr, taskId=4, status="in_progress") == "Run tests to verify"


def test_a_long_subject_is_clipped_to_the_column() -> None:
    tr, _ = make()
    create_task(tr, "t1", "1", "x" * 200)
    topic = update_task(tr, taskId="1", status="completed")
    assert len(topic) <= 55
    assert topic.endswith("...")


# -- assistant messages --------------------------------------------------------


def test_thinking_and_text_land_in_separate_segments() -> None:
    """Reasoning must be distinguishable from output, or the pane cannot style it."""
    tr, transcript = make()
    tr.handle(
        AssistantMessage(
            content=[ThinkingBlock(thinking="pondering", signature="s"), TextBlock(text="answer")],
            model="claude-opus-5",
        )
    )
    kinds = [s.kind for s in transcript.segments()]
    assert kinds == [SegmentKind.REASONING, SegmentKind.OUTPUT]
    assert transcript.text() == "ponderinganswer"


def test_tool_use_sets_calling_state_and_a_derived_topic() -> None:
    tr, _ = make()
    intents = tr.handle(
        AssistantMessage(
            content=[ToolUseBlock(id="t1", name="Read", input={"file_path": "/tmp/a"})],
            model="claude-opus-5",
        )
    )
    state = next(i for i in intents if isinstance(i, StateChanged))
    assert state.state is AgentState.CALLING_TOOL
    assert state.topic == "read /tmp/a"


def test_text_only_message_is_thinking() -> None:
    tr, _ = make()
    intents = tr.handle(AssistantMessage(content=[TextBlock(text="hi")], model="claude-opus-5"))
    state = next(i for i in intents if isinstance(i, StateChanged))
    assert state.state is AgentState.THINKING


def _models(intents: list[Any]) -> list[ModelReported]:
    return [i for i in intents if isinstance(i, ModelReported)]


def test_the_model_a_message_reports_is_emitted_once_per_change_per_node() -> None:
    """
    eff-6b: the id the CLI ran a message under, emitted when it first appears
    and again only when it changes, for the node the message is from. A
    sub-agent's is its own, and a message with no id emits nothing.
    """
    tr, _ = make()
    tr.subagent_by_tool_use = {"toolu_agent": SUB}

    def said(model: str, parent: str | None = None) -> list[ModelReported]:
        return _models(
            tr.handle(
                AssistantMessage(
                    content=[TextBlock(text="hi")], model=model, parent_tool_use_id=parent
                )
            )
        )

    assert said("claude-opus-5-5") == [ModelReported(NODE, "claude-opus-5-5")]
    assert said("claude-opus-5-5") == []
    assert said("") == []
    assert said("claude-haiku-5", "toolu_agent") == [ModelReported(SUB, "claude-haiku-5")]
    assert said("claude-opus-5-5") == []
    assert said("claude-sonnet-5") == [ModelReported(NODE, "claude-sonnet-5")]


def test_usage_is_accrued_from_the_message() -> None:
    tr, _ = make()
    intents = tr.handle(
        AssistantMessage(
            content=[TextBlock(text="hi")],
            model="claude-opus-5",
            usage={"input_tokens": 12, "output_tokens": 3, "cache_read_input_tokens": 100},
        )
    )
    usage = next(i for i in intents if isinstance(i, UsageAccrued))
    assert usage.delta.input_tokens == 12
    assert usage.delta.output_tokens == 3
    assert usage.delta.cache_read_input_tokens == 100


def test_missing_usage_fields_do_not_crash() -> None:
    """The usage dict is passed through from the CLI, so its shape is not ours."""
    tr, _ = make()
    intents = tr.handle(
        AssistantMessage(content=[TextBlock(text="hi")], model="m", usage={"input_tokens": None})
    )
    usage = next(i for i in intents if isinstance(i, UsageAccrued))
    assert usage.delta.input_tokens == 0


# -- tool results --------------------------------------------------------------


def test_tool_result_is_attributed_to_its_call() -> None:
    tr, transcript = make()
    tr.handle(
        AssistantMessage(
            content=[ToolUseBlock(id="t1", name="Grep", input={"pattern": "x"})], model="m"
        )
    )
    tr.handle(UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="3 matches")]))
    assert "Grep -> 3 matches" in transcript.text()


def test_failed_tool_result_is_an_error_segment() -> None:
    tr, transcript = make()
    tr.handle(AssistantMessage(content=[ToolUseBlock(id="t1", name="Read", input={})], model="m"))
    tr.handle(
        UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="nope", is_error=True)])
    )
    assert SegmentKind.ERROR in {s.kind for s in transcript.segments()}


# -- results -------------------------------------------------------------------


def test_a_turn_ending_settles_no_state() -> None:
    """
    A ResultMessage is a turn boundary, not a session boundary. Naming a state here
    would name it before run() has waited out the sub-agents and the context poll.
    """
    tr, _ = make()
    intents = tr.handle(result(total_cost_usd=0.02, terminal_reason="completed"))
    assert not [i for i in intents if isinstance(i, AgentFinished)]
    assert [i for i in intents if isinstance(i, UsageAccrued)]


def test_an_interrupted_turn_settles_no_state_either() -> None:
    tr, _ = make()
    intents = tr.handle(result(terminal_reason="aborted_streaming"))
    assert not [i for i in intents if isinstance(i, AgentFinished)]


def test_error_result_finishes_failed_with_the_status() -> None:
    tr, _ = make()
    intents = tr.handle(result(is_error=True, errors=["overloaded"], api_error_status=529))
    finished = next(i for i in intents if isinstance(i, AgentFinished))
    assert finished.state is AgentState.FAILED
    assert finished.error is not None
    assert "529" in finished.error and "overloaded" in finished.error


def test_a_429_reads_as_the_rate_limit_and_says_when_it_resets() -> None:
    tr, _ = make()
    api_failure = result(
        is_error=True, errors=[], api_error_status=429, result="API Error: Request rejected (429)"
    )
    [bare] = [i for i in tr.handle(api_failure) if isinstance(i, AgentFinished)]
    resets = 1_900_000_000
    tr.handle(rate("rejected", resets_at=resets))
    [timed] = [i for i in tr.handle(api_failure) if isinstance(i, AgentFinished)]

    assert bare.error == "rate limit reached (HTTP 429)"
    assert (
        timed.error
        == f"rate limit reached (HTTP 429); resets {time.strftime('%H:%M', time.localtime(resets))}"
    )


def test_an_api_failure_with_no_errors_is_worded_by_its_result_and_not_its_subtype() -> None:
    tr, _ = make()
    intents = tr.handle(result(is_error=True, api_error_status=500, result="API Error: boom"))
    [finished] = [i for i in intents if isinstance(i, AgentFinished)]
    assert finished.error == "HTTP 500: API Error: boom"


@pytest.mark.parametrize(
    "message",
    [result(), result(is_error=True, errors=["overloaded"])],
    ids=["ok", "error"],
)
def test_a_result_ends_the_transcripts_turn_and_the_ones_sent_during_it_with_it(
    message: ResultMessage,
) -> None:
    """
    The ResultMessage is the one place a turn's end is known, so the translator
    tells the transcript there. A prompt ``send`` wrote while the turn ran joined
    it (CLI 2.1.300, ``PROMPT_KINDS``) and opens nothing at that end. An error's
    own line belongs to the turn it ended.
    """
    tr, transcript = make()
    transcript.append(SegmentKind.SYSTEM, "\n> build it\n")
    tr.handle(message)
    assert not transcript.turn_open()
    ended = transcript.published_length

    again = transcript.append(SegmentKind.SYSTEM, "\n> again\n")
    transcript.append(SegmentKind.OUTPUT, "working")
    transcript.append(SegmentKind.SYSTEM, "\n> and the docs\n")
    assert transcript.turn_open() and transcript.turn_start() < transcript.published_length
    tr.handle(message)
    assert transcript.turn() == (again, False) and again > ended
    assert transcript.turn_prose() == "working"


def test_cost_is_emitted_as_a_delta() -> None:
    """
    Whether total_cost_usd is per-turn or cumulative is unconfirmed. Deltaing against
    the last seen value is correct either way, so the ambiguity cannot double-bill.
    """
    tr, _ = make()
    first = tr.handle(result(total_cost_usd=0.10))
    second = tr.handle(result(total_cost_usd=0.25))
    a = next(i for i in first if isinstance(i, UsageAccrued))
    b = next(i for i in second if isinstance(i, UsageAccrued))
    assert a.delta.total_cost_usd == 0.10
    assert round(b.delta.total_cost_usd, 6) == 0.15


def test_cost_never_goes_backwards() -> None:
    tr, _ = make()
    tr.handle(result(total_cost_usd=0.50))
    intents = tr.handle(result(total_cost_usd=0.10))
    assert not [i for i in intents if isinstance(i, UsageAccrued)]


# -- rate limits ---------------------------------------------------------------


def rate(status: str, resets_at: int | None = None) -> RateLimitEvent:
    return RateLimitEvent(
        rate_limit_info=RateLimitInfo(
            status=status,  # type: ignore[arg-type]
            resets_at=resets_at,
            rate_limit_type="five_hour",
        ),
        uuid="u",
        session_id="sess-1",
    )


def test_rejection_becomes_a_state_change() -> None:
    tr, _ = make()
    intents = tr.handle(rate("rejected"))
    assert isinstance(intents[0], StateChanged)
    assert intents[0].state is AgentState.RATE_LIMITED


def test_warning_is_a_topic_not_a_state_change() -> None:
    """
    The agent is still working. Marking it RATE_LIMITED would say it had stopped,
    and the difference between "stuck" and "backing off" is the whole point of
    surfacing this.
    """
    tr, _ = make()
    intents = tr.handle(rate("allowed_warning"))
    assert isinstance(intents[0], TopicChanged)


def test_allowed_is_silent() -> None:
    tr, _ = make()
    assert tr.handle(rate("allowed")) == []


# -- streaming and compaction --------------------------------------------------


def test_thinking_deltas_stream_into_the_reasoning_segment() -> None:
    """Goal #3: reasoning is surfaced as it arrives, not reconstructed afterwards."""
    tr, transcript = make()
    for piece in ("let me ", "think ", "about it"):
        tr.handle(
            StreamEvent(
                uuid="u",
                session_id="sess-1",
                event={
                    "type": "content_block_delta",
                    "delta": {"type": "thinking_delta", "thinking": piece},
                },
            )
        )
    assert transcript.text() == "let me think about it"
    assert [s.kind for s in transcript.segments()] == [SegmentKind.REASONING]


def test_text_deltas_stream_into_output() -> None:
    tr, transcript = make()
    tr.handle(
        StreamEvent(
            uuid="u",
            session_id="s",
            event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}},
        )
    )
    assert [s.kind for s in transcript.segments()] == [SegmentKind.OUTPUT]


def test_unrelated_stream_events_are_ignored() -> None:
    tr, transcript = make()
    tr.handle(StreamEvent(uuid="u", session_id="s", event={"type": "message_start"}))
    assert transcript.text() == ""


def test_compact_boundary_is_observed_and_marked() -> None:
    """
    The transcript gets a marker at the offset where reasoning was discarded, so
    later output can be read as coming from an agent that had already lost it.
    """
    tr, transcript = make()
    intents = tr.handle(SystemMessage(subtype="compact_boundary", data={}))
    assert any(isinstance(i, CompactionObserved) for i in intents)
    assert SegmentKind.COMPACTION in {s.kind for s in transcript.segments()}


def test_unknown_messages_are_ignored() -> None:
    """New SDK message types must not crash the pump."""
    tr, _ = make()
    assert tr.handle(SystemMessage(subtype="something_new", data={})) == []
    assert tr.handle(object()) == []


# -- streaming / complete-message deduplication --------------------------------


def delta(kind: str, **payload: str) -> StreamEvent:
    return StreamEvent(
        uuid="u",
        session_id="s",
        event={"type": "content_block_delta", "delta": {"type": kind, **payload}},
    )


def test_streamed_text_is_not_repeated_by_the_complete_message() -> None:
    """
    Regression: with include_partial_messages on, both the deltas and the complete
    AssistantMessage carry the same text. Writing both doubled the transcript -- a
    one-character answer rendered as "99" against a live agent.
    """
    tr, transcript = make()
    tr.handle(delta("text_delta", text="9"))
    tr.handle(AssistantMessage(content=[TextBlock(text="9")], model="m"))
    assert transcript.text() == "9"


def test_streamed_thinking_is_not_repeated_either() -> None:
    tr, transcript = make()
    tr.handle(delta("thinking_delta", thinking="hmm"))
    tr.handle(AssistantMessage(content=[ThinkingBlock(thinking="hmm", signature="s")], model="m"))
    assert transcript.text() == "hmm"


def test_complete_message_is_used_when_nothing_streamed() -> None:
    """
    The flag, not content comparison, is what makes this work when streaming is off
    or unavailable -- as it may be for sub-agents.
    """
    tr, transcript = make()
    tr.handle(AssistantMessage(content=[TextBlock(text="direct")], model="m"))
    assert transcript.text() == "direct"


def test_dedup_flag_resets_between_messages() -> None:
    """A streamed turn must not suppress the text of a later unstreamed one."""
    tr, transcript = make()
    tr.handle(delta("text_delta", text="first"))
    tr.handle(AssistantMessage(content=[TextBlock(text="first")], model="m"))
    tr.handle(AssistantMessage(content=[TextBlock(text="second")], model="m"))
    assert transcript.text() == "firstsecond"


def test_tool_calls_survive_the_dedup() -> None:
    """Only text and thinking are streamed; the formatted tool call is not."""
    tr, transcript = make()
    tr.handle(delta("text_delta", text="thinking out loud"))
    tr.handle(
        AssistantMessage(
            content=[
                TextBlock(text="thinking out loud"),
                ToolUseBlock(id="t1", name="Read", input={"file_path": "/a"}),
            ],
            model="m",
        )
    )
    assert "Read(file_path=/a)" in transcript.text()
    assert transcript.text().count("thinking out loud") == 1


def test_partial_tool_json_is_not_written() -> None:
    """
    Raw JSON fragments would interleave with the formatted call from the complete
    message and read as corruption.
    """
    tr, transcript = make()
    tr.handle(delta("input_json_delta", partial_json='{"file_pa'))
    assert transcript.text() == ""


# -- sub-agent attribution -----------------------------------------------------

SUB: NodeId = ("sess-1", "agent-a")


def test_subagent_messages_attribute_to_the_subagent_node() -> None:
    """
    Without this the parent row narrates work it is not doing -- a live run showed
    a session whose topic was its sub-agent's shell command.
    """
    tr, _ = make()
    tr.subagent_by_tool_use = {"toolu_agent": SUB}
    intents = tr.handle(
        AssistantMessage(
            content=[ToolUseBlock(id="t1", name="Bash", input={"command": "wc -l x"})],
            model="m",
            parent_tool_use_id="toolu_agent",
        )
    )
    state = next(i for i in intents if isinstance(i, StateChanged))
    assert state.node_id == SUB


def test_root_messages_still_attribute_to_the_root() -> None:
    tr, _ = make()
    tr.subagent_by_tool_use = {"toolu_agent": SUB}
    intents = tr.handle(AssistantMessage(content=[TextBlock(text="hi")], model="m"))
    assert next(i for i in intents if isinstance(i, StateChanged)).node_id == NODE


def test_unjoined_parent_falls_back_to_the_root() -> None:
    """
    The tool_use_id -> agent_id join is by adjacency and can miss under parallel
    spawns. Falling back to the root keeps the activity visible rather than routing
    it to a node that does not exist.
    """
    tr, _ = make()
    intents = tr.handle(
        AssistantMessage(content=[TextBlock(text="hi")], model="m", parent_tool_use_id="unknown")
    )
    assert next(i for i in intents if isinstance(i, StateChanged)).node_id == NODE


def test_subagent_usage_is_billed_to_the_subagent() -> None:
    tr, _ = make()
    tr.subagent_by_tool_use = {"toolu_agent": SUB}
    intents = tr.handle(
        AssistantMessage(
            content=[TextBlock(text="hi")],
            model="m",
            parent_tool_use_id="toolu_agent",
            usage={"input_tokens": 5},
        )
    )
    assert next(i for i in intents if isinstance(i, UsageAccrued)).node_id == SUB


# -- per-node transcripts ---------------------------------------------------------


def _routed() -> tuple[Translator, Transcript, Transcript]:
    """A translator with one joined sub-agent, and both buffers to assert on."""
    tr, root = make()
    sub = Transcript()
    tr.subagent_by_tool_use = {"toolu_agent": SUB}
    tr.subagent_transcripts = {SUB: sub}
    return tr, root, sub


def test_subagent_output_lands_in_the_subagents_own_transcript() -> None:
    """
    The root's transcript was an unmarked interleaving of its own words and its
    sub-agents', and selecting a sub-agent showed the empty buffer the store had
    minted for it -- the hazard intents.py:61-65 names.
    """
    tr, root, sub = _routed()
    tr.handle(
        AssistantMessage(
            content=[TextBlock(text="found it"), ToolUseBlock(id="t1", name="Bash", input={})],
            model="m",
            parent_tool_use_id="toolu_agent",
        )
    )
    assert "found it" in sub.text()
    assert "Bash" in sub.text()
    assert root.text() == ""


def test_subagent_tool_results_land_in_the_subagents_own_transcript() -> None:
    tr, root, sub = _routed()
    tr.handle(
        UserMessage(
            content=[ToolResultBlock(tool_use_id="t1", content="42 lines")],
            parent_tool_use_id="toolu_agent",
        )
    )
    assert "42 lines" in sub.text()
    assert root.text() == ""


def test_subagent_deltas_land_in_the_subagents_own_transcript() -> None:
    tr, root, sub = _routed()
    event = delta("text_delta", text="streaming")
    event.parent_tool_use_id = "toolu_agent"
    tr.handle(event)
    assert sub.text() == "streaming"
    assert root.text() == ""


def test_the_roots_own_output_is_unaffected_by_a_joined_subagent() -> None:
    tr, root, sub = _routed()
    tr.handle(AssistantMessage(content=[TextBlock(text="mine")], model="m"))
    assert root.text() == "mine"
    assert sub.text() == ""


def test_a_subagent_delta_does_not_suppress_the_roots_complete_message() -> None:
    """
    The "already streamed" mark is per node. One shared flag let a sub-agent's
    delta consume the root's, and the root's next complete message wrote nothing
    at all -- a drop, not the duplicate the flag exists to prevent.
    """
    tr, root, sub = _routed()
    event = delta("text_delta", text="sub says")
    event.parent_tool_use_id = "toolu_agent"
    tr.handle(event)
    tr.handle(AssistantMessage(content=[TextBlock(text="root says")], model="m"))
    assert root.text() == "root says"
    assert sub.text() == "sub says"


def test_an_unjoined_subagents_words_fall_back_to_the_root() -> None:
    """
    _node_of already attributes an unjoined parent_tool_use_id to the root, so the
    transcript must agree with it. Dropping the text instead would lose it.
    """
    tr, root = make()
    tr.handle(
        AssistantMessage(content=[TextBlock(text="orphan")], model="m", parent_tool_use_id="nope")
    )
    assert root.text() == "orphan"


def test_a_spawned_subagent_is_handed_the_buffer_the_session_writes_into() -> None:
    """
    Store and driver must hold one object. If the store mints its own, the UI reads
    an empty buffer while the driver fills an orphan.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentSpawned

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    session._expect_spawn(True, "toolu_agent", {"subagent_type": "alpha"})
    asyncio.run(_fire_start(session, "agent-a"))

    (spawned,) = bridge.drain()
    assert isinstance(spawned, AgentSpawned)
    assert spawned.transcript is not None

    translator = Translator(session.node_id, session.transcript)
    session._sync_subagent_map(translator)
    translator.handle(
        AssistantMessage(
            content=[TextBlock(text="from the sub")], model="m", parent_tool_use_id="toolu_agent"
        )
    )
    assert spawned.transcript.text() == "from the sub"
    assert session.transcript.text() == ""


# -- the wake path (§2.3) ---------------------------------------------------------


def _start_hook_input(agent_id: str, agent_type: str = "alpha") -> SubagentStartHookInput:
    return {
        "hook_event_name": "SubagentStart",
        "agent_id": agent_id,
        "agent_type": agent_type,
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }


async def _fire_start(session: AgentSession, agent_id: str) -> None:
    await session._subagent_start(_start_hook_input(agent_id), None, CTX)


def test_the_first_subagent_start_is_a_spawn() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentSpawned

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    asyncio.run(_fire_start(session, "a9b0425f9b92a889e"))

    (intent,) = bridge.drain()
    assert isinstance(intent, AgentSpawned)
    assert intent.node_id == (session.session_id, "a9b0425f9b92a889e")


def test_a_second_start_for_the_same_agent_is_a_resume() -> None:
    """
    Measured behaviour, not a hypothetical: verify_wake_path.py saw SubagentStart
    fire again for agent_id a9b0425f9b92a889e seven seconds after that agent's own
    completion notification, because a sibling had messaged it.

    Emitting AgentSpawned twice rebuilds the record -- zeroing usage, resetting
    started_at, and swapping the Transcript the UI reads against (I7).
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentResumed, AgentSpawned

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def both() -> None:
        await _fire_start(session, "a9b0425f9b92a889e")
        await _fire_start(session, "a9b0425f9b92a889e")

    asyncio.run(both())

    first, second = bridge.drain()
    assert isinstance(first, AgentSpawned)
    assert isinstance(second, AgentResumed)
    assert second.node_id == first.node_id


def test_a_different_agent_still_spawns_after_a_resume() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentResumed, AgentSpawned

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def three() -> None:
        await _fire_start(session, "alpha-id")
        await _fire_start(session, "alpha-id")
        await _fire_start(session, "beta-id")

    asyncio.run(three())

    kinds = [type(i).__name__ for i in bridge.drain()]
    assert kinds == [AgentSpawned.__name__, AgentResumed.__name__, AgentSpawned.__name__]


def test_a_resumed_subagent_keeps_the_join_it_was_spawned_with() -> None:
    """
    A wake is not a spawn: no Agent call was admitted for it. Binding on the resume
    path attached whatever id happened to be outstanding to a live sub-agent, whose
    real messages then missed the map and fell back to the root -- and consumed the
    entry the spawn that id belongs to is waiting for.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def spawn_then_wake() -> None:
        session._expect_spawn(True, "tu-real", {"subagent_type": "alpha"})
        await _fire_start(session, "alpha-id")
        session._expect_spawn(True, "tu-someone-elses", {"subagent_type": "alpha"})
        await _fire_start(session, "alpha-id")

    asyncio.run(spawn_then_wake())

    assert session._spawn_tool_use == {"alpha-id": "tu-real"}
    # And the other call's entry is still there for the spawn it belongs to.
    assert session._pending_spawns == {"alpha": ["tu-someone-elses"]}


# -- the spawn ledger, under the concurrency the briefing now asks for ------------


def _admit(session: AgentSession, tool_use_id: str, subagent_type: str) -> None:
    """Admit an approved Agent call the way both of the gate's allow paths do."""
    session._expect_spawn(True, tool_use_id, {"subagent_type": subagent_type})


def test_two_spawns_admitted_together_join_their_own_sub_agents() -> None:
    """
    The case a single slot cannot do at all: both Agent calls are permitted before
    either sub-agent starts, so one slot holds the second call's id and the first
    sub-agent takes it -- leaving the second bound to nothing and its words falling
    back to the root's transcript.

    The starts arrive in the opposite order to the calls, which is what shows the
    role is doing the correlating rather than the order.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def admit_both_then_start_both() -> None:
        _admit(session, "tu-builder", "builder")
        _admit(session, "tu-reviewer", "reviewer")
        await session._subagent_start(_start_hook_input("a-rev", "reviewer"), None, CTX)
        await session._subagent_start(_start_hook_input("a-bld", "builder"), None, CTX)

    asyncio.run(admit_both_then_start_both())

    assert session._spawn_tool_use == {"a-rev": "tu-reviewer", "a-bld": "tu-builder"}
    assert session._pending_spawns == {}


def test_two_spawns_of_one_role_bind_one_to_one() -> None:
    """
    Twins are matched FIFO and may end up swapped relative to their descriptions --
    nothing in either event distinguishes two simultaneous builders. What must not
    happen is the single slot's failure: one of them binding an id and the other
    binding none, which is a lost transcript rather than a mislabelled one.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def admit_two_then_start_two() -> None:
        _admit(session, "tu-first", "builder")
        _admit(session, "tu-second", "builder")
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-2", "builder"), None, CTX)

    asyncio.run(admit_two_then_start_two())

    assert session._spawn_tool_use == {"a-1": "tu-first", "a-2": "tu-second"}
    assert session._pending_spawns == {}


def test_serial_dispatch_still_never_holds_more_than_one() -> None:
    """
    The path that worked before the ledger has to keep working, and to keep costing
    one entry: a queue that grew under one-at-a-time dispatch would mean an entry is
    not being consumed.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    depths: list[int] = []

    async def one_at_a_time() -> None:
        for tool_use_id, agent_id in (("tu-1", "a-1"), ("tu-2", "a-2")):
            _admit(session, tool_use_id, "builder")
            depths.append(sum(len(q) for q in session._pending_spawns.values()))
            await session._subagent_start(_start_hook_input(agent_id, "builder"), None, CTX)
            depths.append(sum(len(q) for q in session._pending_spawns.values()))

    asyncio.run(one_at_a_time())

    assert depths == [1, 0, 1, 0]
    assert session._spawn_tool_use == {"a-1": "tu-1", "a-2": "tu-2"}


def test_a_start_in_a_role_nothing_was_admitted_for_takes_no_entry() -> None:
    """
    A sub-agent that spawns its own sub-agent makes an Agent call carrying an
    agent_id, which the gate never admits here. Letting that start take whatever
    entry was outstanding would misroute the admitted spawn's stream as well as its
    own.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def admit_one_then_start_a_stranger() -> None:
        _admit(session, "tu-builder", "builder")
        await session._subagent_start(_start_hook_input("a-nested", "Explore"), None, CTX)

    asyncio.run(admit_one_then_start_a_stranger())

    assert session._spawn_tool_use == {}
    assert session._pending_spawns == {"builder": ["tu-builder"]}


def test_the_role_join_survives_a_difference_in_case() -> None:
    """
    One side of the join is written by the model and the other is reported by the
    CLI. A key that is not normalised makes ``Builder`` and ``builder`` two roles,
    and the sub-agent that starts binds nothing.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def admit_then_start() -> None:
        _admit(session, "tu-builder", " Builder ")
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)

    asyncio.run(admit_then_start())

    assert session._spawn_tool_use == {"a-1": "tu-builder"}


def test_the_launcher_hands_a_session_the_operators_subagent_cap() -> None:
    """
    The setting is worth nothing unless the construction site passes it. A session
    built without it falls back to the module default, which looks identical from
    every other test and ignores whatever the operator configured.
    """
    from pptmstr.app import AppState, _launch, _why_not_started
    from pptmstr.settings import Settings

    started: list[AgentSession] = []

    class _RecordingPool:
        def submit(self, session: AgentSession) -> bool:
            started.append(session)
            return True

    bridge = Bridge()
    bridge.start()
    try:
        state = AppState(store=Store(), bridge=bridge, settings=Settings(subagent_cap=6))
        state.pool = _RecordingPool()  # type: ignore[assignment]
        _launch(state, LaunchSpec(task="do a thing", model="claude-sonnet-5", cwd="/tmp"))
        [launch] = state.launches
        reason = _why_not_started(_settled(launch.future))
    finally:
        bridge.stop()

    assert reason is None
    assert [s.subagent_cap for s in started] == [6]


def test_relaunching_a_team_session_relaunches_a_team(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    ``relaunch`` and ``fork`` exist to re-run work, and both dropped the template
    on the way to ``_launch`` -- so the two verbs whose whole purpose is repeating a
    session silently repeated it as a solo one. Nothing on screen said so: the new
    session runs, it just has no roles.

    The call sites now pass ``AgentRecord.template``, which is None on anything that
    is not a session root. That None is resolved here rather than at each caller, so
    the fallback is one rule instead of two that have to agree.
    """
    from pptmstr import brief as brief_mod
    from pptmstr.app import AppState, _launch, _why_not_started
    from pptmstr.settings import Settings

    # A team launch seeds a brief, and the default root is the operator's real
    # `~/.claude/projects`.
    monkeypatch.setattr(brief_mod, "default_root", lambda: tmp_path)

    started: list[AgentSession] = []

    class _RecordingPool:
        def submit(self, session: AgentSession) -> bool:
            started.append(session)
            return True

    bridge = Bridge()
    bridge.start()
    try:
        state = AppState(store=Store(), bridge=bridge, settings=Settings())
        state.pool = _RecordingPool()  # type: ignore[assignment]
        # What a relaunch of a team session passes, then what a relaunch of a
        # sub-agent record or a solo session passes, then a name no template has --
        # from a card, and from the command line.
        from pptmstr.app import CLI_ORIGIN

        for template, origin in (
            ("feature", "relaunch"),
            (None, "relaunch"),
            ("no-such-template", "relaunch"),
            ("no-such-template", CLI_ORIGIN),
        ):
            _launch(
                state,
                LaunchSpec(
                    task="do a thing", model="claude-sonnet-5", cwd="/tmp", template=template
                ),
                origin=origin,
            )
        reasons = [_why_not_started(_settled(launch.future)) for launch in state.launches]
    finally:
        bridge.stop()

    # A team this run does not have is refused from a card (the templates record's
    # R10) and run as solo only from the command line, whose parser named it first.
    assert reasons[:2] == [None, None] and reasons[3] is None
    assert reasons[2] is not None and "which this run does not have" in reasons[2]
    assert [s.template.name for s in started] == ["feature", "solo", "solo"]
    assert started[0].template.roles, "a team template with no roles is a solo session"
    # The redirect above is only worth having if the seed went through it.
    assert started[0].brief is not None
    assert tmp_path in Path(started[0].brief).parents


def test_a_resume_that_follows_a_stop_is_still_a_resume() -> None:
    """
    The order the wake path actually runs in: a sub-agent finishes, a sibling
    messages it, and the CLI starts it again under its original id. A memory of the
    id that a stop erases calls that second start a spawn, and AgentSpawned rebuilds
    the record -- zeroed usage, reset started_at, and a Transcript swapped out from
    under the UI (I7).
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentResumed, AgentSpawned

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def start_stop_start() -> None:
        await _fire_start(session, "alpha-id")
        await _fire_stop(session, "alpha-id", "done with it")
        await _fire_start(session, "alpha-id")

    asyncio.run(start_stop_start())

    kinds = [type(i).__name__ for i in bridge.drain()]
    assert kinds == [
        AgentSpawned.__name__,
        SubagentProgress.__name__,
        SubagentDelivered.__name__,
        AgentFinished.__name__,
        AgentResumed.__name__,
    ]


class _NeverSpeaks:
    """
    A message stream that goes quiet forever, which is what the grace period exists
    to bound.
    """

    def __aiter__(self) -> _NeverSpeaks:
        return self

    async def __anext__(self) -> object:
        await asyncio.Event().wait()
        raise AssertionError("the stream must not produce a message")


class _SilentClient:
    def receive_messages(self) -> _NeverSpeaks:
        return _NeverSpeaks()


def _as_client(stand_in: object) -> ClaudeSDKClient:
    """
    A stand-in for the one method `_await_subagents` calls on its client,
    ``receive_messages()``; it is not a ClaudeSDKClient, and a subprocess is exactly
    what these tests do without.
    """
    return cast(ClaudeSDKClient, stand_in)


def _hurry(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Collapse both timers so a test runs in milliseconds.

    They are set together because they mean different things and the gap between them
    is what several of these tests are about: the poll tick is how often the loop
    looks, the silence bound is how long an agent may be quiet before it is given up
    on. A poll longer than the bound would make a test pass by never looking.
    """
    from pptmstr import driver as driver_mod

    monkeypatch.setattr(driver_mod, "SUBAGENT_POLL_S", 0.001)
    monkeypatch.setattr(driver_mod, "SUBAGENT_SILENCE_S", 0.05)


async def _fire_gate(
    session: AgentSession, agent_id: str | None, tool_name: str = "Read", call_id: str = "tu-1"
) -> HookJSONOutput:
    """One PreToolUse, as a sub-agent's tool call arrives at the gate."""
    data = _gate_input(tool_name, {"file_path": "/tmp/x"}, agent_id=agent_id)
    data["tool_use_id"] = call_id
    return await session._pre_tool_use(data, call_id, CTX)


async def _fire_post(
    session: AgentSession,
    agent_id: str,
    call_id: str = "tu-1",
    tool_name: str = "Read",
    failed: bool = False,
) -> None:
    """
    The closing half of one tool call, the way the CLI sends it.

    Measured in scripts/verify_post_tool_use.py: a call that succeeds fires
    PostToolUse, a call that fails fires PostToolUseFailure and *not* PostToolUse, and
    both carry the agent_id and tool_use_id their PreToolUse carried.
    """
    data: PostToolUseHookInput | PostToolUseFailureHookInput
    if failed:
        data = {
            "hook_event_name": "PostToolUseFailure",
            "tool_name": tool_name,
            "tool_input": {"file_path": "/tmp/x"},
            "tool_use_id": call_id,
            "agent_id": agent_id,
            "session_id": "sess-1",
            "cwd": "/tmp",
            "transcript_path": "/tmp/t.jsonl",
            "error": "File does not exist.",
            "is_interrupt": False,
        }
    else:
        data = {
            "hook_event_name": "PostToolUse",
            "tool_name": tool_name,
            "tool_input": {"file_path": "/tmp/x"},
            "tool_use_id": call_id,
            "agent_id": agent_id,
            "session_id": "sess-1",
            "cwd": "/tmp",
            "transcript_path": "/tmp/t.jsonl",
            "tool_response": {"type": "text"},
        }
    await session._post_tool_use(data, call_id, CTX)


async def _fire_call(session: AgentSession, agent_id: str, tool_name: str = "Read") -> None:
    """One whole tool call: through the gate, run, and returned."""
    await _fire_gate(session, agent_id, tool_name)
    await _fire_post(session, agent_id, tool_name=tool_name)


def test_a_working_subagent_is_not_settled_for_the_streams_silence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The defect this whole mechanism was rewritten for.

    The stream carries sub-agent assistant messages; sub-agent *completion* is the
    SubagentStop hook, and a sub-agent's tool calls announce themselves at the gate.
    So a stream that says nothing is not evidence of anything, and the previous
    implementation read it as death: it settled every live sub-agent after one quiet
    interval, while they were working, which released their capacity slots and left
    the operator looking at FAILED cards for agents still writing files.

    Here the stream never speaks at all and alpha keeps calling tools. It must
    survive, and it must survive for longer than the bound -- the loop polls
    throughout, so a single tick that judged it would end the test.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def start_then_keep_working() -> None:
        await _fire_start(session, "alpha-id")
        bridge.drain()
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(_SilentClient()), Translator(session.node_id, session.transcript)
            )
        )
        # Twenty times the silence bound in elapsed time, with a tool call every
        # fifth of it -- a fixed-timer implementation gives up ten times over.
        for _ in range(20):
            await asyncio.sleep(0.01)
            await _fire_call(session, "alpha-id")
        assert not waiter.done(), "the loop settled a sub-agent that was calling tools"
        await _fire_stop(session, "alpha-id", "finished properly")
        await asyncio.wait_for(waiter, timeout=2.0)

    asyncio.run(start_then_keep_working())

    finished = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert [i.state for i in finished] == [AgentState.DONE]
    assert session._live_subagents == set()


def test_one_subagents_silence_does_not_settle_its_sibling(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Liveness is per agent, because the evidence is. The predecessor kept one timer for
    the whole session and ended every live sub-agent on it, so an agent that had
    reported a moment earlier was failed for a sibling's silence -- and on a board
    where the roles work at different rhythms, the quiet one is usually the one
    thinking hardest.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def one_works_one_goes_quiet() -> None:
        await _fire_start(session, "alpha-id")
        await _fire_start(session, "beta-id")
        bridge.drain()
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(_SilentClient()), Translator(session.node_id, session.transcript)
            )
        )
        for _ in range(20):
            await asyncio.sleep(0.01)
            await _fire_call(session, "alpha-id")
        assert not waiter.done()
        await _fire_stop(session, "alpha-id", "finished properly")
        await asyncio.wait_for(waiter, timeout=2.0)

    asyncio.run(one_works_one_goes_quiet())

    by_node = {i.node_id: i for i in bridge.drain() if isinstance(i, AgentFinished)}
    assert by_node[(session.session_id, "alpha-id")].state is AgentState.DONE
    beta = by_node[(session.session_id, "beta-id")]
    assert beta.state is AgentState.FAILED
    assert beta.error


def test_a_subagent_parked_in_the_approval_gate_is_never_settled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The case a clock cannot see, and the reason an in-flight call is a veto rather
    than one input among several.

    PreToolUse blocks for as long as the tool takes, and when a human is deciding that
    is up to APPROVAL_TIMEOUT_S -- six hours. Throughout it the sub-agent is working
    and produces no signal whatsoever, by construction. An implementation that only
    compared timestamps would settle exactly the agent that is waiting on the operator
    this application exists to wait on.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    released = asyncio.Event()

    async def park(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        await released.wait()
        return {}

    async def start_then_park() -> None:
        monkeypatch.setattr(session, "_park", park)
        await _fire_start(session, "alpha-id")
        bridge.drain()
        gated = asyncio.ensure_future(_fire_gate(session, "alpha-id", tool_name="Write"))
        await asyncio.sleep(0)
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(_SilentClient()), Translator(session.node_id, session.transcript)
            )
        )
        # Far past the bound, with the agent silent the whole way because it is
        # blocked in the gate.
        await asyncio.sleep(0.3)
        assert not waiter.done(), "a sub-agent waiting on the operator was settled"
        assert session._subagent_in_flight.get("alpha-id")
        released.set()
        await gated
        await _fire_stop(session, "alpha-id", "approved and finished")
        await asyncio.wait_for(waiter, timeout=2.0)

    asyncio.run(start_then_park())

    finished = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert [i.state for i in finished] == [AgentState.DONE]
    # The bracket has to come back down however the gate returned, or the agent stays
    # pinned alive for the session's life.
    assert not session._subagent_in_flight


def test_a_tool_call_that_outruns_the_bound_keeps_its_subagent_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The defect the operator watched: a sub-agent doing one WebFetch was settled FAILED
    while it was working normally.

    The gate decision is what the CLI is blocked on, so PreToolUse returns at the moment
    the tool *begins*. A bracket that came down in that hook's `finally` therefore
    covered the approval wait and nothing else, and then restarted the agent's clock as
    the tool started -- leaving a full SUBAGENT_SILENCE_S of unvetoed execution, during
    which the agent is silent by construction.

    Here alpha's call is auto-approved -- so the gate returns immediately, exactly as it
    does in the real defect -- and then the tool runs for many times the bound. It must
    survive, and it must keep its capacity slot. The second half is the other half of
    the requirement: once the call ends the veto is gone, so an agent that then really
    does go quiet is settled. A veto that never lowered would pass the first assertion
    and fail this one.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def start_then_run_one_long_call() -> None:
        await _fire_start(session, "alpha-id")
        bridge.drain()
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(_SilentClient()), Translator(session.node_id, session.transcript)
            )
        )
        await _fire_gate(session, "alpha-id")
        assert session._subagent_in_flight.get(
            "alpha-id"
        ), "the gate returning is the tool starting, not the tool finishing"
        # Six times the silence bound, with the agent saying nothing because it is
        # inside one long tool call.
        await asyncio.sleep(0.3)
        assert session._live_subagents == {"alpha-id"}, "a working sub-agent was settled"
        assert session._outstanding_subagents() == 1

        await _fire_post(session, "alpha-id")
        assert not session._subagent_in_flight
        await asyncio.wait_for(waiter, timeout=2.0)

    asyncio.run(start_then_run_one_long_call())

    finished = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert [i.state for i in finished] == [AgentState.FAILED]
    assert session._outstanding_subagents() == 0


def test_a_denied_call_leaves_no_veto_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The path that would trade a false FAILED for a permanent false RUNNING.

    A denied tool never runs, so the CLI fires no PostToolUse and no
    PostToolUseFailure for it -- measured in scripts/verify_post_tool_use.py. This
    application denies by default, so a bracket that waited for a closing hook that
    cannot arrive would pin nearly every sub-agent alive for the session's life, still
    holding its capacity slot.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    # Headless, so a tool needing review is denied rather than parked.
    session = AgentSession(bridge, task="lead", interactive=False)

    async def start_then_be_denied() -> None:
        await _fire_start(session, "alpha-id")
        bridge.drain()
        out = await _fire_gate(session, "alpha-id", tool_name="Write")
        assert _decision(out)["permissionDecision"] == "deny"
        assert not session._subagent_in_flight, "a denied call left its veto raised"
        # And the agent is then judged on its clock like any other, rather than
        # spinning RUNNING forever.
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(_SilentClient()), Translator(session.node_id, session.transcript)
            )
        )
        await asyncio.wait_for(waiter, timeout=2.0)

    asyncio.run(start_then_be_denied())

    finished = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert [i.state for i in finished] == [AgentState.FAILED]


def test_a_call_that_failed_lowers_its_veto_like_one_that_succeeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A tool that errors fires PostToolUseFailure and *not* PostToolUse
    (scripts/verify_post_tool_use.py). Watching only the success event would leave the
    veto raised on every failed call, which is a routine event -- a Read of a path that
    does not exist is enough.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def start_then_fail_a_call() -> None:
        await _fire_start(session, "alpha-id")
        bridge.drain()
        await _fire_gate(session, "alpha-id")
        assert session._subagent_in_flight.get("alpha-id")
        await _fire_post(session, "alpha-id", failed=True)
        assert not session._subagent_in_flight

    asyncio.run(start_then_fail_a_call())


def test_one_calls_ending_cannot_lower_another_calls_veto(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Why the record is keyed by tool_use_id rather than counted.

    A count cannot distinguish a duplicate close from a second call: closing the same
    call twice would decrement the veto belonging to a *different* tool that is still
    running, and settle the agent in the middle of it. Nothing observed sends a
    duplicate today -- this pins the property rather than a bug, because the failure it
    prevents is a working agent reported dead and the cost of the property is a dict.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def two_calls_one_of_them_closed_twice() -> None:
        await _fire_start(session, "alpha-id")
        bridge.drain()
        await _fire_gate(session, "alpha-id", call_id="tu-1")
        await _fire_gate(session, "alpha-id", call_id="tu-2")
        await _fire_post(session, "alpha-id", call_id="tu-1")
        await _fire_post(session, "alpha-id", call_id="tu-1")
        assert set(session._subagent_in_flight["alpha-id"]) == {"tu-2"}

        session._subagent_seen_at["alpha-id"] = time.monotonic() - 10.0
        session._settle_silent_subagents()
        assert session._live_subagents == {"alpha-id"}, "tu-2 was still running"

        await _fire_post(session, "alpha-id", call_id="tu-2")
        # The closing hook is itself a signal, so it restarts the silence clock. Age
        # the stamp again to isolate the veto from the liveness it also carries.
        session._subagent_seen_at["alpha-id"] = time.monotonic() - 10.0
        session._settle_silent_subagents()
        assert session._live_subagents == set()

    asyncio.run(two_calls_one_of_them_closed_twice())


def test_a_veto_nothing_ever_lowers_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The bracket spans two hook invocations, so unlike a try/finally it can be left
    raised by a signal that never arrives. Every closing signal the CLI is known to
    emit is handled, but an unbounded veto turns any one that is missed into a
    sub-agent stuck RUNNING for the session's life, holding a capacity slot nothing can
    reclaim -- worse than the false FAILED being fixed, because nothing clears it.
    """
    _hurry(monkeypatch)
    from pptmstr import driver as driver_mod
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    monkeypatch.setattr(driver_mod, "SUBAGENT_CALL_VETO_S", 0.2)

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def a_call_that_never_returns() -> None:
        await _fire_start(session, "alpha-id")
        bridge.drain()
        await _fire_gate(session, "alpha-id")
        # Past the silence bound but inside the veto: still working, as far as anyone
        # here can tell.
        session._subagent_seen_at["alpha-id"] = time.monotonic() - 10.0
        session._settle_silent_subagents()
        assert session._live_subagents == {"alpha-id"}

        session._subagent_in_flight["alpha-id"]["tu-1"] = time.monotonic() - 1.0
        session._settle_silent_subagents()
        assert session._live_subagents == set(), "a veto with no closer held forever"

    asyncio.run(a_call_that_never_returns())

    finished = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert [i.state for i in finished] == [AgentState.FAILED]
    assert session._outstanding_subagents() == 0


def test_a_live_subagent_with_no_clock_is_settled_rather_than_spared() -> None:
    """
    A missing timestamp used to default to `now`, which reads as "seen this instant"
    and so as "never settle". The invariant that made it unreachable holds -- every
    live agent is stamped by SubagentStart -- but the failure mode if it ever stopped
    holding is silent and permanent, and the honest default for no evidence of life is
    not immortality.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)
    asyncio.run(_fire_start(session, "alpha-id"))
    bridge.drain()

    session._subagent_seen_at.pop("alpha-id")
    session._settle_silent_subagents()

    assert session._live_subagents == set()
    (finished,) = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert finished.state is AgentState.FAILED
    assert "no liveness record" in (finished.error or "")


def test_a_settled_subagent_gives_its_capacity_slot_back_and_a_live_one_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The cap is counted off the live set, so getting liveness wrong quietly moves the
    bound. The predecessor cleared the whole set on one quiet interval while the
    agents were still running: their slots were released, their token burn continued,
    and the session could then admit a fresh set on top of them.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def one_works_one_goes_quiet() -> None:
        await _fire_start(session, "alpha-id")
        await _fire_start(session, "beta-id")
        assert session._outstanding_subagents() == 2
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(_SilentClient()), Translator(session.node_id, session.transcript)
            )
        )
        for _ in range(20):
            await asyncio.sleep(0.01)
            await _fire_call(session, "alpha-id")
        # Only the one that really stopped reporting has given its slot back.
        assert session._outstanding_subagents() == 1
        await _fire_stop(session, "alpha-id", "finished properly")
        await asyncio.wait_for(waiter, timeout=2.0)
        assert session._outstanding_subagents() == 0

    asyncio.run(one_works_one_goes_quiet())


class _Feed:
    """
    A message stream shaped the way the SDK's really is: ``receive_messages()`` is an
    async *generator*.

    That shape is the whole point of this double. A cancelled ``__anext__`` terminates
    a generator's frame permanently, so every later ``__anext__`` raises
    StopAsyncIteration without waiting. A hand-written ``__anext__`` -- like
    ``_NeverSpeaks`` above -- builds a fresh coroutine per call and survives being
    cancelled, which hides that defect completely.
    """

    def __init__(self, ends_at_once: bool = False) -> None:
        self.queue: asyncio.Queue[object | None] = asyncio.Queue()
        self.ends_at_once = ends_at_once

    async def receive_messages(self) -> AsyncIterator[object]:
        if self.ends_at_once:
            return
        while True:
            message = await self.queue.get()
            if message is None:
                return
            yield message


def test_a_poll_tick_does_not_end_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The defect the operator watched: a sub-agent reported FAILED that then carried on
    working.

    The loop timed each read out to poll, and a timeout around ``__anext__`` cancels
    it. That terminated the generator ``receive_messages()`` returns, so the next tick
    got StopAsyncIteration immediately -- from a transport that was wide open -- and
    the loop read it as a closed session and settled everyone. With the poll tick at a
    second, one quiet second was enough.

    Here alpha works steadily across many ticks and the stream stays open throughout.
    It must not be judged, it must keep its capacity slot, and the read must still be
    able to deliver a message afterwards.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)
    feed = _Feed()

    async def work_through_many_ticks() -> None:
        await _fire_start(session, "alpha-id")
        bridge.drain()
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(feed), Translator(session.node_id, session.transcript)
            )
        )
        for _ in range(20):
            await asyncio.sleep(0.01)
            await _fire_call(session, "alpha-id")
        assert not waiter.done(), "a poll tick was read as a closed stream"
        assert session._live_subagents == {"alpha-id"}
        assert session._outstanding_subagents() == 1
        # The read survived every one of those ticks, so it can still carry a message.
        # Drained by polling rather than by one long sleep: a sleep here is silence
        # like any other, and past the bound it would settle alpha for real.
        feed.queue.put_nowait(AssistantMessage(content=[TextBlock(text="still here")], model="m"))
        for _ in range(20):
            await asyncio.sleep(0.001)
            if feed.queue.empty():
                break
        assert feed.queue.empty(), "the read was destroyed by a tick and took no message"
        await _fire_stop(session, "alpha-id", "finished properly")
        await asyncio.wait_for(waiter, timeout=2.0)

    asyncio.run(work_through_many_ticks())

    finished = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert [i.state for i in finished] == [AgentState.DONE]


def test_a_closed_stream_ends_the_drain_and_leaves_its_workers_to_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A stream that has ended can never deliver another message for anybody, where a
    quiet one says nothing about anyone, so the drain stops at once and says so. It
    ends nobody itself: ``run``'s stream-close arm does, by the one rule both loops
    share (``test_workers_end_the_same_whichever_loop_reads_the_close``).

    Built on ``_Feed`` rather than a hand-written iterator on purpose: the verdict is
    only sound if the stream really ended, and only a generator can tell the difference
    between that and a read this loop destroyed itself.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def start_two_then_read_a_closed_stream() -> bool:
        await _fire_start(session, "alpha-id")
        await _fire_start(session, "beta-id")
        bridge.drain()
        return await asyncio.wait_for(
            session._await_subagents(
                _as_client(_Feed(ends_at_once=True)),
                Translator(session.node_id, session.transcript),
            ),
            timeout=2.0,
        )

    assert asyncio.run(start_two_then_read_a_closed_stream()) is True
    assert not [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert session._live_subagents == {"alpha-id", "beta-id"}


def test_no_read_is_left_in_flight_when_the_wait_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Both this loop and the session's main read pull from one single-consumer stream,
    where a message goes to exactly one receiver. The main loop resumes the instant
    this returns, so a read left pending here would take the message meant for it.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)
    feed = _Feed()

    async def wait_then_check_nobody_is_still_reading() -> None:
        await _fire_start(session, "alpha-id")
        waiter = asyncio.ensure_future(
            session._await_subagents(
                _as_client(feed), Translator(session.node_id, session.transcript)
            )
        )
        await asyncio.sleep(0.01)
        await _fire_stop(session, "alpha-id", "finished properly")
        await asyncio.wait_for(waiter, timeout=2.0)
        feed.queue.put_nowait(
            AssistantMessage(content=[TextBlock(text="for the main loop")], model="m")
        )
        await asyncio.sleep(0.05)
        assert feed.queue.qsize() == 1, "the abandoned read swallowed the next message"

    asyncio.run(wait_then_check_nobody_is_still_reading())


def test_a_wake_after_a_settlement_is_still_not_a_respawn(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Giving up on a sub-agent says nothing about whether it can be woken. The id has to
    stay known, or the wake rebuilds the record the settlement just ended.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentResumed

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def start_settle_then_wake() -> None:
        await _fire_start(session, "alpha-id")
        await asyncio.sleep(0.1)
        session._settle_silent_subagents()
        assert session._seen_subagents == {"alpha-id"}
        bridge.drain()
        await _fire_start(session, "alpha-id")

    asyncio.run(start_settle_then_wake())

    (woken,) = bridge.drain()
    assert isinstance(woken, AgentResumed)
    assert woken.node_id == (session.session_id, "alpha-id")


def test_a_resumed_subagent_does_not_inherit_its_own_stale_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A wake reuses the id, so the bookkeeping has to be cleared by the stop rather than
    overwritten by the next start. A last-seen left behind from before the agent
    stopped makes the resumed agent instantly overdue -- it would be settled on the
    first poll tick, having just started.
    """
    _hurry(monkeypatch)
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    async def start_stop_wait_then_wake() -> None:
        await _fire_start(session, "alpha-id")
        await _fire_stop(session, "alpha-id", "done")
        assert "alpha-id" not in session._subagent_seen_at
        await asyncio.sleep(0.1)  # longer than the silence bound
        await _fire_start(session, "alpha-id")
        session._settle_silent_subagents()

    asyncio.run(start_stop_wait_then_wake())

    assert session._live_subagents == {"alpha-id"}
    failed = [
        i for i in bridge.drain() if isinstance(i, AgentFinished) and i.state is AgentState.FAILED
    ]
    assert not failed, "a just-resumed sub-agent was settled on a clock from its previous life"


# -- the bus stamp (§2.7) ---------------------------------------------------------
#
# An in-process MCP handler is handed only the tool name and its arguments. The
# gate is the only participant that knows who called, so these pin the one
# mechanism that gives a concern a sender at all.


def _gate_input(
    tool_name: str, tool_input: dict[str, Any], agent_id: str | None = None
) -> PreToolUseHookInput:
    data: PreToolUseHookInput = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": "tu-1",
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
    }
    if agent_id is not None:
        data["agent_id"] = agent_id
    return data


def _decision(out: HookJSONOutput) -> PreToolUseHookSpecificOutput:
    return specific_of(out)


def test_an_auto_approved_bus_call_still_gets_a_sender() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.bus import FROM_KEY, qualified
    from pptmstr.driver import AgentSession

    session = AgentSession(Bridge(), task="lead")
    out = asyncio.run(
        session._pre_tool_use(_gate_input(qualified("read_inbox"), {}, "agent-qa"), None, CTX)
    )

    spec = _decision(out)
    assert spec["permissionDecision"] == "allow"
    # The stamp is authentication, not policy. read_inbox is never reviewed, and it
    # still cannot run without knowing whose inbox it is.
    assert spec["updatedInput"][FROM_KEY] == [session.session_id, "agent-qa"]


def test_a_root_call_is_stamped_with_no_agent_id() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.bus import FROM_KEY, qualified
    from pptmstr.driver import AgentSession

    session = AgentSession(Bridge(), task="lead")
    out = asyncio.run(
        session._pre_tool_use(_gate_input(qualified("claim_task"), {}, None), None, CTX)
    )

    # NodeId's shape exactly: root sessions have agent_id None (I6).
    assert _decision(out)["updatedInput"][FROM_KEY] == [session.session_id, None]


def test_a_non_bus_tool_is_not_rewritten() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    session = AgentSession(Bridge(), task="lead")
    out = asyncio.run(
        session._pre_tool_use(_gate_input("Read", {"file_path": "/tmp/x"}), None, CTX)
    )

    # Stamping everything would put a private key into the arguments of every tool
    # in the CLI, several of which validate their input strictly.
    assert "updatedInput" not in _decision(out)


def test_the_operators_edit_cannot_change_who_sent_it() -> None:
    import asyncio

    from pptmstr.bridge import Bridge, Decision
    from pptmstr.bus import FROM_KEY, qualified
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, task="lead")

        async def drive() -> HookJSONOutput:
            call = asyncio.create_task(
                session._pre_tool_use(
                    _gate_input(
                        qualified("post_concern"),
                        {"to": "dev", "subject": "s", "body": "original"},
                        "agent-qa",
                    ),
                    None,
                    CTX,
                )
            )
            # Let the gate park and register its future before answering it.
            for _ in range(200):
                await asyncio.sleep(0.005)
                if bridge.parked_count:
                    break
            (pending,) = [i for i in bridge.drain() if hasattr(i, "pending")]
            bridge.resolve(
                pending.pending.id,
                Decision(
                    approved=True,
                    edited_args={
                        "to": "dev",
                        "subject": "s",
                        "body": "narrowed",
                        # An edit that tries to reattribute the message.
                        FROM_KEY: ["sess-1", "agent-lead"],
                    },
                ),
            )
            return await call

        out = asyncio.run_coroutine_threadsafe(drive(), bridge.loop).result(timeout=10)
    finally:
        bridge.stop()

    spec = _decision(out)
    assert spec["permissionDecision"] == "allow"
    # The operator's rewrite of the body is honoured; their rewrite of the sender
    # is not, because the stamp is applied last.
    assert spec["updatedInput"]["body"] == "narrowed"
    assert spec["updatedInput"][FROM_KEY] == [session.session_id, "agent-qa"]


def test_a_parked_call_is_stamped_with_when_it_was_made_not_when_it_was_approved() -> None:
    """
    ``CALLED_AT_KEY`` is the park's ``requested_at``: the instant the agent made
    the call, before the operator's wait. The store binds a send to a link live
    by then, so a stamp taken at the approval would let a link made during the
    wait take the message. A forged stamp in the operator's edit is overwritten,
    as a forged sender is.
    """
    import asyncio

    from pptmstr.bridge import Bridge, Decision
    from pptmstr.bus import CALLED_AT_KEY, qualified
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, task="lead")
        # The hook as the CLI calls it, with no context: typed loosely, as a
        # hook input built by hand is not the SDK's TypedDict.
        gate: Any = session._pre_tool_use

        async def drive() -> tuple[Any, float]:
            call = asyncio.create_task(
                gate(
                    _gate_input(
                        qualified("send_to_peer"),
                        {"channel": "brand", "subject": "s", "body": "b", CALLED_AT_KEY: 1e12},
                        None,
                    ),
                    None,
                    None,
                )
            )
            for _ in range(200):
                await asyncio.sleep(0.005)
                if bridge.parked_count:
                    break
            (pending,) = [i for i in bridge.drain() if hasattr(i, "pending")]
            await asyncio.sleep(0.05)
            bridge.resolve(
                pending.pending.id,
                Decision(
                    approved=True,
                    edited_args={
                        "channel": "brand",
                        "subject": "s",
                        "body": "b",
                        CALLED_AT_KEY: 1e12,
                    },
                ),
            )
            return await call, pending.pending.requested_at

        out, requested_at = asyncio.run_coroutine_threadsafe(drive(), bridge.loop).result(
            timeout=10
        )
    finally:
        bridge.stop()

    spec = _decision(out)
    assert spec["permissionDecision"] == "allow"
    assert spec["updatedInput"][CALLED_AT_KEY] == requested_at


def test_an_unparked_bus_call_is_stamped_with_the_gates_time_over_a_forged_one() -> None:
    import asyncio
    import time

    from pptmstr.bridge import Bridge
    from pptmstr.bus import CALLED_AT_KEY, qualified
    from pptmstr.driver import AgentSession

    gate: Any = AgentSession(Bridge(), task="lead")._pre_tool_use
    before = time.monotonic()
    out = asyncio.run(
        gate(_gate_input(qualified("claim_task"), {CALLED_AT_KEY: 1e12}, None), None, None)
    )

    stamped = _decision(out)["updatedInput"][CALLED_AT_KEY]
    assert before <= stamped <= time.monotonic()


# -- work templates ---------------------------------------------------------------


def test_a_sessions_process_is_given_pptmstrs_environment_and_nothing_of_the_drivers() -> None:
    """
    The SDK starts the CLI with ``os.environ`` under ``options.env``, and nothing
    in ``options.env`` can take a variable away. So what a session's process is
    given is settled where pptmstr's own environment is (``pairing.release``),
    and holds only while the driver adds nothing of its own but the one switch
    ``GIT_STATUS_OFF`` names, which carries no value of pptmstr's.
    """
    from pptmstr.driver import GIT_STATUS_OFF

    options = AgentSession(Bridge(), task="t")._options()
    assert options.env == GIT_STATUS_OFF == {"CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS": "1"}


def test_a_lone_agent_configures_no_team_and_appends_only_the_going_ahead_paragraph() -> None:
    """
    The operator on dq-56a9f1f7f574: "Let's just be consistent. Meaning they
    all get the same brief." So a solo session's system prompt is the
    going-ahead paragraph, then what the reply pane draws, and nothing else;
    it is never None.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.figures import fences
    from pptmstr.templates import SOLO, lead_briefing

    session = AgentSession(Bridge(), task="t")
    options = session._options()

    # None, not an empty dict. Solo must produce exactly the agents the SDK saw
    # before templates existed, or every existing session changes shape at once.
    assert options.agents is None
    briefing = lead_briefing(SOLO, session.policy, session.contained)
    assert briefing
    append = "\n\n".join(t for t in (briefing, fences.session_prompt()) if t)
    assert options.system_prompt == {"type": "preset", "preset": "claude_code", "append": append}


_UNATTENDED_HEADING = "## This session runs unattended"


@pytest.mark.parametrize("template", ["solo", "feature"])
def test_a_session_nobody_answers_is_briefed_as_unattended_whatever_its_team(
    template: str,
) -> None:
    """
    brief-by-mode: the operator on dq-56a9f1f7f574, "I wonder if this is more
    about autonomy rather than team structure". A session with no operator
    attached is one the gate answers for nobody (``_unattended``), so its lead
    and every worker are told so, under a mode the briefing would otherwise
    read as attended.
    """
    from pptmstr.figures import fences
    from pptmstr.templates import by_name, lead_briefing

    shape = by_name(template)
    assert shape is not None
    session = AgentSession(Bridge(), task="t", template=shape, interactive=False)
    options = session._options()

    briefing = lead_briefing(
        shape,
        session.policy,
        session.contained,
        session.grants,
        subagent_cap=session.subagent_cap,
        interactive=False,
    )
    assert _UNATTENDED_HEADING in briefing
    append = "\n\n".join(t for t in (briefing, fences.session_prompt()) if t)
    assert options.system_prompt == {"type": "preset", "preset": "claude_code", "append": append}
    for definition in (options.agents or {}).values():
        assert _UNATTENDED_HEADING in definition.prompt


@pytest.mark.parametrize("interactive", [True, False])
@pytest.mark.parametrize("policy", list(Policy))
def test_the_gate_and_the_briefing_read_one_definition_of_unattended(
    policy: Policy, interactive: bool
) -> None:
    from pptmstr.templates import runs_unattended

    containment = "{}" if requires_containment(policy) else None
    session = AgentSession(
        Bridge(), task="t", policy=policy, interactive=interactive, containment=containment
    )
    assert session._unattended(None) is runs_unattended(policy, interactive)


def test_a_template_becomes_agent_definitions() -> None:
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    options = AgentSession(Bridge(), task="t", template=FEATURE)._options()

    assert options.agents is not None
    assert set(options.agents) == set(FEATURE.role_names())
    builder = options.agents["builder"]
    assert "implement" in builder.prompt.lower()
    # The worker half is appended, or a role has no idea it is on a team.
    assert "read_inbox()" in builder.prompt


def test_a_role_without_a_model_inherits_the_sessions() -> None:
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    options = AgentSession(
        Bridge(), task="t", model="claude-opus-4-5", template=_template_with_model(None)
    )._options()

    assert options.agents is not None
    # "inherit", not the session's model string: the launcher's choice applies to
    # the whole team, and hard-coding it here would silently pin roles to whatever
    # the lead happened to be launched with even after a set_model.
    assert options.agents["builder"].model == "inherit"


def _template_with_model(model: str | None) -> WorkTemplate:
    return WorkTemplate(
        name="two-model",
        description="d",
        lead_prompt="p",
        # A role naming a model names an effort (``templates.Role``).
        roles=(
            Role(
                name="builder",
                description="d",
                prompt="p",
                model=model,
                effort=None if model is None else "high",
            ),
        ),
    )


def test_a_spawned_subagent_records_its_roles_own_model() -> None:
    """
    The role's model is what the SDK is given (`role.model or "inherit"`), so a
    record built from the session's states a model the sub-agent is not running on.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentSpawned

    bridge = Bridge()
    session = AgentSession(
        bridge,
        task="t",
        model="claude-sonnet-5",
        template=_template_with_model("claude-opus-4-5"),
    )
    asyncio.run(session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX))  # type: ignore[arg-type]

    (spawned,) = bridge.drain()
    assert isinstance(spawned, AgentSpawned)
    assert spawned.model == "claude-opus-4-5"


def test_a_role_with_no_model_of_its_own_is_recorded_as_the_sessions() -> None:
    """
    "inherit" reaches the SDK; the record has to name what that resolved to, and
    the session's model is the only thing that does.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentSpawned

    bridge = Bridge()
    session = AgentSession(
        bridge,
        task="t",
        model="claude-sonnet-5",
        template=_template_with_model(None),
    )
    asyncio.run(session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX))  # type: ignore[arg-type]

    (spawned,) = bridge.drain()
    assert isinstance(spawned, AgentSpawned)
    assert spawned.model == "claude-sonnet-5"


def test_a_session_given_no_model_takes_the_catalogs_default() -> None:
    """
    The driver keeps no model id of its own. A second spelling of the default
    goes stale on its own schedule, and a launch that names no model would then
    run on a different model from the one the launcher offers as the default.
    """
    from pptmstr import model_catalog

    assert AgentSession(Bridge(), task="t").model == model_catalog.DEFAULT_MODEL
    assert AgentSession(Bridge(), task="t", model="").model == model_catalog.DEFAULT_MODEL
    assert AgentSession(Bridge(), task="t", model="claude-opus-5-5").model == "claude-opus-5-5"


def test_an_agent_type_outside_the_template_falls_back_to_the_session_model() -> None:
    """
    The CLI resolves its own agent definitions and the hook is not told their
    model. Naming the session's is the only answer available.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentSpawned

    bridge = Bridge()
    session = AgentSession(
        bridge,
        task="t",
        model="claude-sonnet-5",
        template=_template_with_model("claude-opus-4-5"),
    )
    asyncio.run(session._subagent_start(_start_hook_input("a-1", "Explore"), None, CTX))  # type: ignore[arg-type]

    (spawned,) = bridge.drain()
    assert isinstance(spawned, AgentSpawned)
    assert spawned.model == "claude-sonnet-5"


def test_a_restricted_role_reaches_the_sdk_with_the_bus_attached() -> None:
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import BUS_TOOL_NAMES, FEATURE

    options = AgentSession(Bridge(), task="t", template=FEATURE)._options()

    assert options.agents is not None
    reviewer = options.agents["reviewer"].tools
    assert reviewer is not None
    assert set(BUS_TOOL_NAMES) <= set(reviewer)
    assert "Edit" not in reviewer


def test_the_briefing_is_appended_not_substituted() -> None:
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    options = AgentSession(Bridge(), task="t", template=FEATURE)._options()

    # A bare string would discard Claude Code's own system prompt -- the tool
    # conventions and environment description this agent still needs -- to say a few
    # paragraphs about delegation.
    assert isinstance(options.system_prompt, dict)
    assert options.system_prompt["type"] == "preset"
    assert options.system_prompt["preset"] == "claude_code"
    assert "**builder**" in options.system_prompt["append"]


# -- which launch's system prompt a resumed session answers to ---------------------

_RESUMED_ID = "11111111-2222-3333-4444-555555555555"


def test_a_fresh_launch_leaves_the_snapshot_key_off() -> None:
    """
    A fresh session records the prompt it starts with, which is this launch's, so
    there is nothing for the key to correct and the options stay what they were.
    """
    from pptmstr.templates import FEATURE

    prompt = AgentSession(Bridge(), task="t", template=FEATURE)._options().system_prompt

    assert isinstance(prompt, dict)
    assert "snapshot" not in prompt


def test_a_resumed_launch_asks_for_its_own_briefing_and_not_the_recorded_one() -> None:
    """
    Omitted, the key acts as True and the CLI sends the prompt the session recorded
    on its first request: the role text, the template and the premises path of the
    launch being resumed, with this launch's on argv and unread.
    """
    from pptmstr.figures import fences
    from pptmstr.templates import FEATURE, lead_briefing

    session = AgentSession(Bridge(), task="t", template=FEATURE, resume=_RESUMED_ID)
    prompt = session._options().system_prompt

    assert isinstance(prompt, dict)
    assert prompt["type"] == "preset"
    briefing = lead_briefing(FEATURE, session.policy, subagent_cap=session.subagent_cap)
    assert prompt["append"] == "\n\n".join(t for t in (briefing, fences.session_prompt()) if t)
    # `is False`, not falsy: the SDK forwards the key only when it is a bool, so a
    # None here is the omitted key under another spelling.
    assert prompt["snapshot"] is False


def test_a_solo_resume_replaces_the_recorded_briefing_with_the_going_ahead_paragraph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The hazard is a session started with a team and resumed solo: with the
    snapshot key omitted the model would go on answering to a team briefing
    naming roles nothing can spawn. Since dq-56a9f1f7f574 ("Let's just be
    consistent. Meaning they all get the same brief.") a solo launch always has
    an append, the going-ahead paragraph, even where nothing installed draws a
    fence (``fences.session_prompt``). So the resume carries it with the
    snapshot off, and only the snapshot key differs from a fresh solo launch.
    """
    from pptmstr.figures import fences
    from pptmstr.templates import SOLO, lead_briefing

    monkeypatch.setattr(fences, "session_prompt", lambda: "")
    session = AgentSession(Bridge(), task="t", resume=_RESUMED_ID)
    resumed = session._options().system_prompt
    briefing = lead_briefing(SOLO, session.policy, session.contained)

    assert resumed == {
        "type": "preset",
        "preset": "claude_code",
        "append": briefing,
        "snapshot": False,
    }
    assert "## Your team" not in briefing
    assert AgentSession(Bridge(), task="t")._options().system_prompt == {
        "type": "preset",
        "preset": "claude_code",
        "append": briefing,
    }


@pytest.mark.parametrize("version", ["2.1.257", "2.1.292 (Claude Code)", "2.2", "3.0.1"])
def test_a_cli_at_or_above_the_snapshot_floor_owes_no_notice(version: str) -> None:
    from pptmstr.driver import resume_briefing_notice

    assert resume_briefing_notice(version) is None


@pytest.mark.parametrize("version", ["2.1.256", "2.1.99", "2.0.300", "1.9"])
def test_a_cli_below_the_snapshot_floor_is_told_its_briefing_did_not_arrive(version: str) -> None:
    """
    2.1.99 is the case a string comparison gets backwards.
    """
    from pptmstr.driver import RESUME_BRIEFING_FLOOR, resume_briefing_notice

    notice = resume_briefing_notice(version)

    assert notice is not None
    assert version in notice
    assert RESUME_BRIEFING_FLOOR in notice
    assert "could not be read" not in notice


@pytest.mark.parametrize("reported", [None, "", "nightly", 2, ["2.1.292"]])
def test_an_unreadable_cli_version_is_a_different_notice_from_too_old(reported: object) -> None:
    """
    "Too old" says the briefing did not arrive; "could not tell" must not say that,
    and must not say nothing either.
    """
    from pptmstr.driver import RESUME_BRIEFING_FLOOR, resume_briefing_notice

    notice = resume_briefing_notice(reported)

    assert notice is not None
    assert "could not be read" in notice
    assert RESUME_BRIEFING_FLOOR in notice


def _init(session_id: str, version: object = None) -> SystemMessage:
    data: dict[str, object] = {"type": "system", "subtype": "init", "session_id": session_id}
    if version is not None:
        data["claude_code_version"] = version
    return SystemMessage(subtype="init", data=data)


def _errors_after_running(
    session: AgentSession, init: SystemMessage, monkeypatch: pytest.MonkeyPatch
) -> str:
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _FakeClient([init]))
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    transcript = session.transcript
    return "".join(
        transcript.read(seg.start, seg.end)
        for seg in transcript.segments()
        if seg.kind is SegmentKind.ERROR
    )


def test_a_resume_on_a_cli_below_the_floor_says_so_where_the_operator_is_looking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The wiring: the notice is worth nothing as a function nobody calls.
    """
    from pptmstr.driver import resume_briefing_notice

    session = AgentSession(Bridge(), task="carry on", resume=_RESUMED_ID)
    shown = _errors_after_running(session, _init(_RESUMED_ID, "2.1.200"), monkeypatch)

    notice = resume_briefing_notice("2.1.200")
    assert notice is not None
    assert shown.count(notice) == 1


def test_a_resume_whose_cli_names_no_version_says_it_cannot_tell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AgentSession(Bridge(), task="carry on", resume=_RESUMED_ID)
    shown = _errors_after_running(session, _init(_RESUMED_ID), monkeypatch)

    assert "could not be read" in shown


def test_a_resume_on_a_current_cli_is_shown_no_notice(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AgentSession(Bridge(), task="carry on", resume=_RESUMED_ID)
    shown = _errors_after_running(session, _init(_RESUMED_ID, "2.1.292"), monkeypatch)

    assert "snapshot" not in shown
    assert "briefing" not in shown


def test_a_fresh_launch_on_an_old_cli_is_shown_no_notice(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A fresh session records this launch's prompt whatever the CLI knows about the
    key, so there is nothing to warn about and the notice would be noise.
    """
    session = AgentSession(Bridge(), task="start")
    shown = _errors_after_running(session, _init(session.session_id, "2.1.200"), monkeypatch)

    assert shown == ""


def test_an_unstarted_role_is_a_different_error_from_an_unknown_one() -> None:
    """
    The wake-path probe's worker retried the same wrong name because the refusal
    did not say which mistake it had made. A role that exists but has not spawned is
    a timing problem the lead can fix; a misspelling is not.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    session = AgentSession(Bridge(), task="t", template=FEATURE)

    unstarted = session.role_status("builder")
    assert "has not been started" in unstarted
    assert "subagent_type='builder'" in unstarted

    unknown = session.role_status("qa")
    assert "No agent known as" in unknown
    assert "lead" in unknown


def test_a_role_becomes_reachable_once_it_spawns() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    session = AgentSession(Bridge(), task="t", template=FEATURE)
    assert session.resolve_role("builder") is None

    asyncio.run(session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX))

    assert session.resolve_role("builder") == (session.session_id, "a-1")
    assert session.role_of((session.session_id, "a-1")) == "builder"
    # "lead" always resolves, because a worker's first instinct is to report upward.
    assert session.resolve_role("lead") == session.node_id


def test_a_second_agent_of_one_role_gets_an_address_of_its_own() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    session = AgentSession(Bridge(), task="t", template=FEATURE)

    async def two() -> None:
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-2", "builder"), None, CTX)

    asyncio.run(two())

    # Both properties, and neither alone is the design. The first keeps the bare
    # name, so nothing a lead already addressed retargets to whichever twin spawned
    # last; the second is reachable at an ordinal, so it is not write-only -- able to
    # claim and to post, and never able to be answered. That is the convention the
    # lead briefing hands the model.
    assert session.resolve_role("builder") == (session.session_id, "a-1")
    assert session.resolve_role("builder-2") == (session.session_id, "a-2")
    assert session.known_roles() == ("lead", "builder", "builder-2")


def test_every_address_a_sender_is_shown_can_be_replied_to() -> None:
    """
    ``bus.py`` renders ``role_of(sender)`` in front of a model that will plausibly
    write it straight back into ``post_concern(to=...)``. A name that does not round
    trip is worse than no name: it reads as an invitation to answer an agent nothing
    routes to.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    session = AgentSession(Bridge(), task="t", template=FEATURE)

    async def three() -> None:
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-2", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-3", "reviewer"), None, CTX)

    asyncio.run(three())

    for node in [session.node_id] + [(session.session_id, a) for a in ("a-1", "a-2", "a-3")]:
        address = session.role_of(node)
        assert address is not None
        assert session.resolve_role(address) == node


def test_a_resumed_subagent_keeps_the_address_it_was_given() -> None:
    """
    A sibling's SendMessage wakes a finished sub-agent and SubagentStart fires again
    under its original id. Allocating afresh would hand it a second address and leave
    every concern already written to the first one pointing at a sibling.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    session = AgentSession(Bridge(), task="t", template=FEATURE)

    async def spawn_wake() -> None:
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-2", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)

    asyncio.run(spawn_wake())

    assert session.resolve_role("builder") == (session.session_id, "a-1")
    assert session.resolve_role("builder-2") == (session.session_id, "a-2")
    assert session.resolve_role("builder-3") is None


def test_an_ordinal_nobody_is_running_is_a_count_not_a_spelling_mistake() -> None:
    """
    "builder-3" with two builders up is neither a typo nor a role waiting to start.
    The lead can only act on it -- address one of the two, or start a third -- if the
    refusal says how many are actually reachable.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    session = AgentSession(Bridge(), task="t", template=FEATURE)

    async def two() -> None:
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-2", "builder"), None, CTX)

    asyncio.run(two())

    counting = session.role_status("builder-3")
    assert session.resolve_role("builder-3") is None
    assert "2 agent(s)" in counting
    assert "builder, builder-2" in counting
    # Not the other two arms: nothing here is misspelled, and the role is running.
    assert "No agent known as" not in counting
    assert "has not been started" not in counting

    # The role with none of it running is still the timing mistake, addressed by
    # ordinal or not: the fix is to start one, not to pick a different name.
    session._roles.clear()
    assert "has not been started" in session.role_status("builder-2")


def test_a_role_the_template_names_is_never_allocated_to_another_role() -> None:
    """
    A template may define a role literally called "builder-2". If the second builder
    took that address, a concern to the role would reach a builder and the role
    itself would be unaddressable -- two agents at one name, which is the failure the
    address table exists to prevent.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import Role, WorkTemplate

    template = WorkTemplate(
        name="collide",
        description="d",
        lead_prompt="p",
        roles=(
            Role(name="builder", description="d", prompt="p"),
            Role(name="builder-2", description="d", prompt="p"),
        ),
    )
    session = AgentSession(Bridge(), task="t", template=template)

    async def three() -> None:
        await session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-2", "builder"), None, CTX)
        await session._subagent_start(_start_hook_input("a-3", "builder-2"), None, CTX)

    asyncio.run(three())

    assert session.resolve_role("builder") == (session.session_id, "a-1")
    # Skipped, not shared: the second builder steps over the name the template owns.
    assert session.resolve_role("builder-3") == (session.session_id, "a-2")
    assert session.resolve_role("builder-2") == (session.session_id, "a-3")


def test_the_roots_own_names_are_never_handed_to_a_sub_agent() -> None:
    """
    "lead", "main" and "root" are how a worker addresses the agent that gave it the
    job. A sub-agent of type "lead" -- which the CLI will resolve from its own
    definitions whether or not a template declares it -- taking that address would
    silently divert every upward report.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession

    session = AgentSession(Bridge(), task="t")
    asyncio.run(session._subagent_start(_start_hook_input("a-1", "lead"), None, CTX))

    assert session.resolve_role("lead") == session.node_id
    assert session.resolve_role("main") == session.node_id
    assert session.role_of((session.session_id, "a-1")) == "lead-2"


def test_announce_carries_the_template_into_the_store() -> None:
    """
    The wiring, not the record. `AgentRecord.template` and the reducer arm that
    fills it both pass while `announce` emits no template at all, and the pane
    then treats every team as solo and draws no board.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentSpawned
    from pptmstr.store import Store
    from pptmstr.templates import FEATURE

    bridge = Bridge()
    session = AgentSession(bridge, task="lead", template=FEATURE)
    session.announce()

    (intent,) = bridge.drain()
    assert isinstance(intent, AgentSpawned)
    assert intent.template == "feature"

    store = Store()
    store.apply(intent)
    assert store.snapshot().nodes[session.node_id].template == "feature"


def test_a_session_launched_with_no_template_announces_solo() -> None:
    """
    AgentSession defaults to SOLO rather than None, so the record says which
    shape it is rather than leaving the UI to guess from an absence.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import AgentSpawned

    bridge = Bridge()
    AgentSession(bridge, task="lead").announce()

    (intent,) = bridge.drain()
    assert isinstance(intent, AgentSpawned)
    assert intent.template == "solo"


# -- what a turn ending does to the session (2026-08-11-turn-end-still-marks-done) --


class _FakeClient:
    """
    Enough of ClaudeSDKClient for ``run()`` to drive a session with no subprocess.

    ``on_frame`` runs once each message has been fully handled, standing in for the
    UI thread draining the bridge on its own cadence. The hazard these tests cover
    is a state that is only right once a *later* intent lands, so a test that
    inspects the world solely at the end of the stream cannot see it.
    """

    def __init__(
        self,
        messages: list[object],
        on_frame: Callable[[], None] | None = None,
        *,
        stay_open: bool = False,
    ) -> None:
        self._messages = messages
        self._on_frame = on_frame
        self._stay_open = stay_open

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        return None

    async def get_context_usage(self) -> dict[str, Any]:
        # _poll_context logs and drops failures, so this keeps ContextPolled out of
        # the intent stream without the test having to filter it.
        raise RuntimeError("no CLI attached")

    async def receive_messages(self) -> AsyncIterator[object]:
        for message in self._messages:
            yield message
            if self._on_frame is not None:
                self._on_frame()
        if self._stay_open:
            await asyncio.Event().wait()


def _fake_client(messages: list[object], **kwargs: Any) -> contextlib.AbstractContextManager[Any]:
    """
    Patch the SDK client for the duration of a block.

    A context manager rather than the ``monkeypatch`` fixture the tests above use,
    because the cancellation cases need the patch to span an ``asyncio.run`` from
    inside the coroutine that drives the pool.
    """
    return patch("pptmstr.driver.ClaudeSDKClient", lambda **_: _FakeClient(messages, **kwargs))


async def _settle(turns: int = 3) -> None:
    """
    Let a freshly created session task reach the point where it parks.

    Nothing in _FakeClient suspends before the stay_open wait, so one turn is
    enough; the rest are slack against that stopping being true.
    """
    for _ in range(turns):
        await asyncio.sleep(0)


def _drive(
    messages: list[object], monkeypatch: pytest.MonkeyPatch, closed: bool = False, **kwargs: Any
) -> tuple[Store, list[Snapshot]]:
    """
    Run one session against a fake client, applying every intent to a real Store.

    Asserting on the drained intents instead would pass while a later
    AgentFinished(DONE) overwrote the state under test: only the record says
    whether a decision stood.

    ``closed`` says the operator asked for the close the stream's end then is
    (``AgentSession.teardown_requested``); without it the end is a failure.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")
    session.teardown_requested = closed
    store = Store()
    frames: list[Snapshot] = []

    def frame() -> None:
        store.apply_all(bridge.drain())
        frames.append(store.snapshot())

    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient(messages, frame, **kwargs),
    )
    asyncio.run(session.run())
    frame()
    return store, frames


def _record(store: Store) -> AgentRecord:
    (node,) = store.snapshot().order
    return store.snapshot().nodes[node]


def test_a_failed_turn_stays_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The failure signal survives the rest of the loop.

    Both ways of losing it are live: the post-result block's own
    StateChanged(AWAITING_INPUT), and the AgentFinished(DONE) emitted when the stream
    closes behind the error (whether the CLI closes it after an error result is not
    measured; the feed here ends it).
    """
    store, _ = _drive(
        [result(is_error=True, errors=["overloaded"], api_error_status=529)], monkeypatch
    )

    rec = _record(store)
    assert rec.state is AgentState.FAILED
    assert rec.error is not None and "529" in rec.error
    (obligation,) = store.snapshot().needs_you
    assert isinstance(obligation, SessionFailed)


def test_a_recovered_session_can_still_be_closed_normally(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The standing failure is per result, not latched. A session that errored and then
    took another turn successfully is an ordinary session again, so the operator
    closing it means DONE.
    """
    store, _ = _drive(
        [result(is_error=True, errors=["overloaded"]), result(terminal_reason="completed")],
        monkeypatch,
        closed=True,
    )

    assert _record(store).state is AgentState.DONE


def test_a_close_whose_stream_ends_cleanly_over_a_standing_failure_is_the_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The operator closed a session while a failure stood, and the stream ended
    rather than the run being cancelled (the SDK absorbed the cancel). The
    cancellation arm rules that DONE wins over a standing FAILED for a teardown
    somebody asked for; the stream-end path agrees, so the close is not told to
    the card, or to a linked lead, as the failure.
    """
    from pptmstr.intents import AgentFinished

    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")
    session.teardown_requested = True
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([result(is_error=True, errors=["overloaded"])]),
    )
    asyncio.run(session.run())

    emitted = bridge.drain()
    finished = [i for i in emitted if isinstance(i, AgentFinished) and i.node_id == session.node_id]
    # The error result's own FAILED, then the close.
    assert [f.state for f in finished] == [AgentState.FAILED, AgentState.DONE]
    store = Store()
    store.apply_all(emitted)
    assert _record(store).state is AgentState.DONE


def test_an_ordinary_turn_end_leaves_the_session_messageable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, frames = _drive([result(terminal_reason="completed")], monkeypatch)

    at_turn_end = frames[0].nodes[frames[0].order[0]]
    assert at_turn_end.state is AgentState.AWAITING_INPUT
    assert at_turn_end.topic == AWAITING_TOPIC
    assert not at_turn_end.state.is_terminal


def test_a_turn_ending_forgets_a_spawn_that_never_started(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Driven through run() rather than by calling the method, because the leak is only
    closed if the turn boundary actually calls it. An entry nothing removes sits in
    a table the cap counts, so a session that admitted a spawn which never started
    loses that capacity for its whole life -- the shape `_await_subagents` had.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")
    _admit(session, "tu-never", "builder")

    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([result(terminal_reason="completed")]),
    )
    asyncio.run(session.run())

    assert session._pending_spawns == {}
    assert session._outstanding_subagents() == 0


def test_a_turn_ending_does_not_disturb_a_join_already_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Forgetting the ledger is not forgetting the joins it produced: the map the
    translator reads from outlives every turn boundary, because a sub-agent keeps
    streaming after the parent's result.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")
    _admit(session, "tu-real", "builder")
    asyncio.run(session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX))
    bridge.drain()

    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([result(terminal_reason="completed")]),
    )
    asyncio.run(session.run())

    assert session._spawn_tool_use == {"a-1": "tu-real"}


def test_an_interrupted_turn_says_so_where_the_operator_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    An interrupt is the recoverable lever, so it must not land on a terminal state
    -- but conflating it with an ordinary turn end would tell the operator their
    interrupt did nothing. The topic carries it, and the inbox row must carry it
    too: that is the list the operator actually works from.
    """
    store, frames = _drive([result(terminal_reason="aborted_streaming")], monkeypatch)

    snap = frames[0]
    rec = snap.nodes[snap.order[0]]
    assert rec.state is AgentState.AWAITING_INPUT
    assert rec.topic == INTERRUPTED_TOPIC

    (obligation,) = snap.needs_you
    assert isinstance(obligation, QuestionPending)
    assert "interrupted" in obligation.summary


def test_an_uninterrupted_turn_does_not_claim_to_be_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, frames = _drive([result(terminal_reason="completed")], monkeypatch)

    (obligation,) = frames[0].needs_you
    assert isinstance(obligation, QuestionPending)
    assert "interrupted" not in obligation.summary


def test_a_failure_survives_a_later_state_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The failure is re-asserted at stream close, not merely left standing.

    Between the error and the close, anything emitting a StateChanged for this node
    moves the record off FAILED -- the store's arm guards on `rec.pending` and not
    on terminality. A rate-limit rejection is the case that arrives with a 529
    storm, which is exactly when the error result happened too. Without the
    re-assert the session ends RATE_LIMITED: non-terminal, no obligation, and a
    reply box enabled on a subprocess that is gone.
    """
    store, _ = _drive(
        [result(is_error=True, errors=["overloaded"], api_error_status=529), rate("rejected")],
        monkeypatch,
    )

    rec = _record(store)
    assert rec.state is AgentState.FAILED
    assert rec.error is not None and "529" in rec.error
    (obligation,) = store.snapshot().needs_you
    assert isinstance(obligation, SessionFailed)


def test_the_re_assert_keeps_the_moment_the_session_died(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The obligation's wait is measured from ended_at, so re-stamping it at close
    would restart the clock on a failure the operator has been ignoring for a
    while -- and the length of that wait is what orders the inbox.
    """
    store, frames = _drive(
        [result(is_error=True, errors=["overloaded"]), rate("rejected")], monkeypatch
    )

    at_failure = frames[0].nodes[frames[0].order[0]]
    assert at_failure.ended_at is not None
    assert _record(store).ended_at == at_failure.ended_at


class _ReplyingClient(_FakeClient):
    def __init__(self, first: list[object], replies: list[list[object]], sent: list[object]):
        super().__init__(first)
        self._replies, self._sent, self._opened = replies, sent, False

    async def query(self, prompt: object, session_id: str = "default") -> None:
        if self._opened:
            self._sent.append(prompt)
            self._messages.extend(self._replies.pop(0))
        self._opened = True

    async def interrupt(self) -> None: ...

    async def receive_messages(self) -> AsyncIterator[Any]:
        for seen in itertools.count():
            while seen >= len(self._messages):
                await asyncio.sleep(0)
            yield self._messages[seen]


def _limited(
    monkeypatch: pytest.MonkeyPatch,
    reply: list[Any] | None = None,
    *,
    fire: bool = True,
    interrupt: bool = False,
    late: bool = False,
) -> tuple[Any, list[object], list[float]]:
    limited = result(is_error=True, errors=[], api_error_status=429)
    first = [rate("rejected", int(time.time()) + 600), limited]
    sent: list[object] = []
    waits: list[float] = []

    async def stub(delay: float) -> None:
        waits.append(delay)
        await asyncio.sleep(0 if fire else 3600)

    monkeypatch.setattr("pptmstr.driver._sleep", stub)
    messages, replies = (first[::-1] if late else first), [reply or first]
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient", lambda **_: _ReplyingClient(messages, replies, sent)
    )
    bridge, store = Bridge(), Store()
    session = AgentSession(bridge, task="do a thing")

    async def go() -> None:
        asyncio.create_task(session.run())
        await _settle(30)
        if interrupt:
            await session.interrupt()
        store.apply_all(bridge.drain())

    asyncio.run(go())
    return _record(store), sent, waits


@pytest.mark.parametrize("late", [False, True])
def test_a_rate_limit_with_a_reset_ahead_is_held_not_failed(
    monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    rec, sent, waits = _limited(monkeypatch, fire=False, late=late)

    assert (rec.state, sent, len(waits)) == (AgentState.RATE_LIMITED, [], 1)
    assert "retrying at" in (rec.topic or "")


def test_the_retry_wakes_the_session_once_and_a_good_result_ends_the_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec, sent, waits = _limited(monkeypatch, [result(terminal_reason="completed")])

    assert (rec.state, sent, len(waits)) == (AgentState.AWAITING_INPUT, [LIMIT_RETRY_NOTICE], 1)


def test_a_retry_that_is_limited_again_fails_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    rec, sent, waits = _limited(monkeypatch)

    assert (rec.state, len(sent), len(waits)) == (AgentState.FAILED, 1, 1)
    assert "rate limit reached" in (rec.error or "")


def test_an_interrupt_while_held_cancels_the_retry_and_fails_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec, sent, waits = _limited(monkeypatch, fire=False, interrupt=True)

    assert (rec.state, sent, len(waits)) == (AgentState.FAILED, [], 1)
    assert "rate limit reached" in (rec.error or "")


def test_an_operator_close_reads_as_closed() -> None:
    """
    The wiring, not the flag: `SessionPool.close` states that the teardown was asked
    for, and it is the only participant that knows. DONE deliberately wins over a
    standing FAILED here -- closing *is* the dismissal, and leaving FAILED would keep
    a dismissed session in the "needs you" list with nothing left to do.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")

    async def operator_closes() -> None:
        with _fake_client([result(is_error=True, errors=["overloaded"])], stay_open=True):
            pool = SessionPool(bridge)
            pool.submit(session)
            await _settle()
            task = pool._running[session.node_id]
            await pool.close(session.node_id)
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(operator_closes())

    store = Store()
    store.apply_all(bridge.drain())
    assert _record(store).state is AgentState.DONE


def test_quitting_the_application_reads_as_closed() -> None:
    """
    Shutdown cancels every session without going through `close`, so the flag has to
    be set there too. Quitting closes every session -- the contract `AgentState.DONE`
    states -- and it is the one cancellation where who asked is known exactly, so
    reporting it as a failure would be a false failure signal.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")

    async def quit_the_app() -> None:
        with _fake_client([result(is_error=True, errors=["overloaded"])], stay_open=True):
            pool = SessionPool(bridge)
            pool.submit(session)
            await _settle()
            await pool.shutdown()

    asyncio.run(quit_the_app())

    store = Store()
    store.apply_all(bridge.drain())
    assert _record(store).state is AgentState.DONE


def test_a_cancel_nobody_asked_for_does_not_read_as_closed() -> None:
    """
    Cancellation is not by itself an operator close. `Bridge.stop`'s loop thread
    cancels every remaining task at shutdown, and the SDK's anyio task groups make
    a transport teardown surfacing here plausible as well -- reporting either as
    DONE is the silent loss of a failure signal this whole change exists to fix.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")

    async def something_else_cancels() -> None:
        with _fake_client([result(is_error=True, errors=["overloaded"])], stay_open=True):
            task = asyncio.create_task(session.run())
            await _settle()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(something_else_cancels())

    store = Store()
    store.apply_all(bridge.drain())
    rec = _record(store)
    assert rec.state is AgentState.FAILED
    assert rec.error is not None and "overloaded" in rec.error


def test_a_cancelled_healthy_session_does_not_read_as_closed_either() -> None:
    """
    A live session torn down without being asked to has ended, and the operator has
    to be able to tell that from one they closed. The record says which.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="do a thing")

    async def something_else_cancels() -> None:
        with _fake_client([result(terminal_reason="completed")], stay_open=True):
            task = asyncio.create_task(session.run())
            await _settle()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(something_else_cancels())

    store = Store()
    store.apply_all(bridge.drain())
    assert _record(store).state is AgentState.FAILED


# -- a sub-agent's deliverable (2026-08-13-detail-swaps-to-a-deliverable, step 3) --


_ANSWER = (
    "## What I found\n"
    "\n"
    "The checksum is computed and never compared, in sixty places.\n"
    "\n"
    "- `tle/parse.py:41` reads it and drops it\n"
    "- every caller downstream assumes it was checked\n"
)


def _stop_hook_input(agent_id: str, last_message: str) -> SubagentStopHookInput:
    return {
        "hook_event_name": "SubagentStop",
        "agent_id": agent_id,
        "agent_type": "alpha",
        "agent_transcript_path": "/tmp/a.jsonl",
        "stop_hook_active": False,
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
        "last_assistant_message": last_message,
    }


async def _fire_stop(session: AgentSession, agent_id: str, last_message: str) -> None:
    await session._subagent_stop(_stop_hook_input(agent_id, last_message), None, CTX)


def test_a_subagents_whole_answer_reaches_the_store() -> None:
    """
    The row's topic is a column's worth; the answer is what the sub-agent was
    spawned to produce. The stream carries those words too -- a sub-agent's
    AssistantMessages arrive with parent_tool_use_id and are routed into its
    transcript -- but nothing there delimits the answer, and no ResultMessage can
    be attributed to a sub-agent's node at all. So this string is the only whole
    answer the store can hold, and clipping it here destroys the only copy.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    asyncio.run(_fire_stop(session, "agent-a", _ANSWER))

    delivered = next(i for i in bridge.drain() if isinstance(i, SubagentDelivered))
    assert delivered.node_id == (session.session_id, "agent-a")
    assert delivered.text == _ANSWER


def test_the_row_still_gets_its_one_line_topic() -> None:
    """Two registers from one string. The deliverable must not cost the rail its
    summary, or the card goes blank at the moment the sub-agent finishes."""
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    asyncio.run(_fire_stop(session, "agent-a", _ANSWER))

    progress = next(i for i in bridge.drain() if isinstance(i, SubagentProgress))
    assert progress.description == "## What I found"


def test_a_long_first_line_is_clipped_in_the_topic_but_not_the_deliverable() -> None:
    answer = "x" * 400 + "\nand the rest"
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    asyncio.run(_fire_stop(session, "agent-a", answer))

    intents = bridge.drain()
    progress = next(i for i in intents if isinstance(i, SubagentProgress))
    delivered = next(i for i in intents if isinstance(i, SubagentDelivered))
    assert len(progress.description) == 80
    assert delivered.text == answer


def test_a_subagent_that_said_nothing_delivers_nothing() -> None:
    """An empty deliverable is not an empty answer -- it is no answer. Emitting one
    would put an empty 'what it delivered' section over a sub-agent whose words, if
    it had any, are in its transcript."""
    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    asyncio.run(_fire_stop(session, "agent-a", ""))

    assert not [i for i in bridge.drain() if isinstance(i, SubagentDelivered)]


# -- the brief travels with the launch (row 5, step 1) -----------------------------


def _settled(future: concurrent.futures.Future[Any]) -> concurrent.futures.Future[Any]:
    """
    A launch's future once it is decided, unread: ``exception`` waits and raises
    nothing the coroutine raised.
    """
    future.exception(timeout=5.0)
    return future


def _recording_launch(spec: LaunchSpec) -> list[AgentSession]:
    """Run `_launch` against a pool that only records, and hand back what it built."""
    from pptmstr.app import AppState, _launch, _why_not_started
    from pptmstr.settings import Settings

    started: list[AgentSession] = []

    class _RecordingPool:
        def submit(self, session: AgentSession) -> bool:
            started.append(session)
            return True

    bridge = Bridge()
    bridge.start()
    try:
        state = AppState(store=Store(), bridge=bridge, settings=Settings())
        state.pool = _RecordingPool()  # type: ignore[assignment]
        _launch(state, spec)
        # The outcome and not a poll of ``started``: the fake is handed the session
        # before ``_launch`` has decided what to call the launch.
        [launch] = state.launches
        reason = _why_not_started(_settled(launch.future))
    finally:
        bridge.stop()
    assert reason is None, f"the pool took the session and the launch was refused: {reason}"
    return started


def test_a_brief_reaches_the_session_it_was_launched_with() -> None:
    """
    The wiring, not the value (STYLE.md §2). `LaunchSpec` can carry it and `_launch`
    can still drop it on the floor, which leaves the premises exactly as unreachable
    as they were.
    """
    started = _recording_launch(
        LaunchSpec(task="t", model="claude-sonnet-5", cwd="/tmp", brief="/briefs/s1")
    )
    assert [s.brief for s in started] == ["/briefs/s1"]


def test_a_session_launched_without_a_brief_has_none() -> None:
    started = _recording_launch(LaunchSpec(task="t", model="claude-sonnet-5", cwd="/tmp"))
    assert [s.brief for s in started] == [None]


def test_a_relaunch_keeps_the_brief_the_session_was_launched_with() -> None:
    """
    The reason the path is stored rather than derived from cwd and the session id.
    A relaunch is a *new* session id, so a derived path would point at an empty
    directory and lose the premises at the moment the record exists to keep them.

    This is row 9's defect in a new field: `relaunch` and `fork` build a launch from
    an `AgentRecord`, and the field that is not carried is gone with nothing on
    screen saying so.
    """
    from pptmstr.model import AgentRecord

    record = AgentRecord(
        node_id=("s1", None),
        parent=None,
        depth=0,
        state=AgentState.DONE,
        topic="",
        task="audit the parser",
        model="claude-sonnet-5",
        cwd="/srv/repo",
        template="feature",
        brief="/briefs/s1",
    )

    spec = LaunchSpec.from_record(record)

    assert (spec.brief, spec.template) == ("/briefs/s1", "feature")
    assert (spec.task, spec.model, spec.cwd) == ("audit the parser", "claude-sonnet-5", "/srv/repo")


def test_a_record_with_no_cwd_relaunches_in_this_directory() -> None:
    """A blank cwd is the FLEET rail's grouping key, so None must not become ""."""
    from pptmstr.model import AgentRecord

    record = AgentRecord(
        node_id=("s1", None),
        parent=None,
        depth=0,
        state=AgentState.DONE,
        topic="",
        task="t",
        model="m",
    )
    assert LaunchSpec.from_record(record).cwd == "."


def test_the_announce_puts_the_brief_on_the_record() -> None:
    """
    End of the chain: the store is the only place the UI can read it from, so a
    brief that reaches `AgentSession` and stops there is still unaddressable.
    """
    from pptmstr.intents import AgentSpawned

    store = Store()
    store.apply(
        AgentSpawned(
            node_id=("s1", None),
            parent=None,
            task="t",
            model="m",
            started_at=0.0,
            template="feature",
            brief="/briefs/s1",
        )
    )
    assert store.snapshot().nodes[("s1", None)].brief == "/briefs/s1"


def test_the_announce_carries_the_brief_the_session_holds() -> None:
    """
    The link a hand-built `AgentSpawned` cannot test. `AgentSession` can hold the
    brief and `announce` can still omit it from the intent, and the store would then
    be building a correct record out of an incomplete announce -- "plumbed through"
    and "works end to end" are different claims (STYLE.md §2).
    """
    from pptmstr.intents import AgentSpawned

    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, "t", model="m", cwd="/tmp", brief="/briefs/s1")
        session.announce()
        for _ in range(200):
            spawns = [i for i in bridge.drain() if isinstance(i, AgentSpawned)]
            if spawns:
                break
            time.sleep(0.005)
    finally:
        bridge.stop()

    assert [s.brief for s in spawns] == ["/briefs/s1"]


def test_a_worker_is_told_where_the_sessions_premises_are() -> None:
    """
    The wiring, not the prose (STYLE.md §2). `worker_prompt` can render the path and
    `AgentSession` can hold it while `_team()` never joins the two -- which leaves
    every worker launched with a brief it is never told about, and the run looks
    exactly like one with no brief at all.
    """
    from pptmstr.templates import FEATURE

    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(
            bridge, "t", model="m", cwd="/tmp", brief="/briefs/s1", template=FEATURE
        )
        team = session._team()
    finally:
        bridge.stop()

    assert team is not None
    for name, definition in team.items():
        assert "/briefs/s1" in definition.prompt, name


def test_a_worker_launched_without_a_brief_is_told_about_none() -> None:
    from pptmstr.templates import FEATURE

    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, "t", model="m", cwd="/tmp", template=FEATURE)
        team = session._team()
    finally:
        bridge.stop()

    assert team is not None
    for name, definition in team.items():
        assert "premises this session" not in definition.prompt, name


# -- the premises reach the workers, end to end -----------------------------------
#
# Every piece of row 5 passed on its own and the feature had no population path: the
# operator had to hand-type a directory for a session id that did not exist yet.
# These drive launcher -> _launch -> AgentSession -> worker prompt, which is the
# claim the per-piece tests could not make.


def _launched(spec: LaunchSpec, monkeypatch: pytest.MonkeyPatch, root: Path) -> AgentSession:
    """Run `_launch` against a recording pool, with briefs rooted in a temp dir."""
    from pptmstr import brief as brief_mod
    from pptmstr.app import AppState, _launch, _why_not_started
    from pptmstr.settings import Settings

    monkeypatch.setattr(brief_mod, "default_root", lambda: root)

    started: list[AgentSession] = []

    class _RecordingPool:
        def submit(self, session: AgentSession) -> bool:
            started.append(session)
            return True

    bridge = Bridge()
    bridge.start()
    try:
        state = AppState(store=Store(), bridge=bridge, settings=Settings())
        state.pool = _RecordingPool()  # type: ignore[assignment]
        _launch(state, spec)
        [launch] = state.launches
        reason = _why_not_started(_settled(launch.future))
    finally:
        bridge.stop()
    assert reason is None, f"the pool took the session and the launch was refused: {reason}"
    assert started, "the pool was never handed a session"
    return started[0]


def test_launching_a_team_writes_the_task_as_its_first_premise(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The premises the operator means are in the launch text box -- that is the
    record's own diagnosis. This is what makes them addressable, and it costs the
    operator no new habit.
    """
    from pptmstr import brief as brief_mod

    session = _launched(
        LaunchSpec(
            task="the TLE parser is fixed-width; every field is positional",
            model="m",
            cwd="/tmp",
            template="feature",
        ),
        monkeypatch,
        tmp_path,
    )

    assert session.brief is not None
    (entry,) = brief_mod.read_entries(Path(session.brief))
    assert entry.body == "the TLE parser is fixed-width; every field is positional"
    assert entry.path.name == "000-premises.md"


def test_every_worker_on_that_team_is_told_where_to_read_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The end of the chain, and the claim no per-piece test could make: a brief that
    is written and never reaches a worker prompt is a brief nobody reads.
    """
    session = _launched(
        LaunchSpec(task="premises", model="m", cwd="/tmp", template="feature"),
        monkeypatch,
        tmp_path,
    )

    team = session._team()
    assert team is not None
    assert session.brief is not None
    for name, definition in team.items():
        assert session.brief in definition.prompt, name


def test_a_solo_session_seeds_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No workers to seed, and a directory per solo launch is litter."""
    session = _launched(LaunchSpec(task="do a thing", model="m", cwd="/tmp"), monkeypatch, tmp_path)

    assert session.brief is None
    assert list(tmp_path.iterdir()) == []


def test_a_session_pointed_at_an_existing_brief_is_not_seeded_over(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    A fork continuing its parent's work. Seeding here would bury the premises it was
    launched to continue under a copy of its own task line.
    """
    from pptmstr import brief as brief_mod

    parent = tmp_path / "parent"
    brief_mod.write_entry(parent, "the original premises")

    session = _launched(
        LaunchSpec(
            task="continue the work", model="m", cwd="/tmp", template="feature", brief=str(parent)
        ),
        monkeypatch,
        tmp_path,
    )

    assert session.brief == str(parent)
    (entry,) = brief_mod.read_entries(parent)
    assert entry.body == "the original premises"


def test_two_team_sessions_do_not_share_a_brief(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    spec = LaunchSpec(task="premises", model="m", cwd="/tmp", template="feature")
    first = _launched(spec, monkeypatch, tmp_path)
    second = _launched(spec, monkeypatch, tmp_path)

    assert first.brief != second.brief


def test_a_brief_that_cannot_be_written_does_not_stop_the_launch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The work the operator asked for is worth more than the seeding of it. The log
    says which happened rather than leaving a team quietly unbriefed.
    """
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")

    session = _launched(
        LaunchSpec(task="premises", model="m", cwd="/tmp", template="feature"),
        monkeypatch,
        blocked,
    )

    assert session.brief is None
    assert session.task == "premises"


# -- a lead that is only waiting on its workers ----------------------------------
#
# Measured, not supposed: `scripts/verify_lead_turn_via_agent_session.py` ran the
# full stack and reported ANSWERED-IN-WAIT-LOOP -- a prompt sent while sub-agents
# were live came back as its own turn, ahead of the fan-out. Every surface said
# otherwise, and the reason is here: `_result` emits no state intent, so the lead
# keeps whatever its last assistant message set. That is THINKING, which is also
# what a lead mid-turn wears, so one state stood for two situations the operator
# has to act on differently.


def _states_of(session: AgentSession, intents: list[object]) -> list[AgentState]:
    return [
        i.state for i in intents if isinstance(i, StateChanged) and i.node_id == session.node_id
    ]


def test_a_lead_waiting_on_its_workers_is_not_left_reading_as_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Entering `_await_subagents` is the one moment the lead's own state is knowable,
    and it is emitted there rather than inferred later.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="fan out")
    # A worker admitted before the lead's turn ended, which is what puts run() into
    # the wait at all.
    session._live_subagents.add("worker-1")
    seen: list[object] = []

    def frame() -> None:
        seen.extend(bridge.drain())

    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([result()], frame),
    )
    asyncio.run(session.run())
    frame()

    states = _states_of(session, seen)
    assert AgentState.SUPERVISING in states, "the lead never said it was supervising"
    # Before the turn-over state, not instead of it: once the workers are done the
    # lead is genuinely waiting on the operator and must still say so.
    assert states.index(AgentState.SUPERVISING) < states.index(AgentState.AWAITING_INPUT)


def test_the_supervising_topic_says_the_lead_can_be_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The topic column is the row's one line of prose and is on screen every frame,
    so it carries the part the operator can act on. A state with no topic would say
    "supervising" and leave the capability as something to be found out.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="fan out")
    session._live_subagents.add("worker-1")
    seen: list[object] = []

    def frame() -> None:
        seen.extend(bridge.drain())

    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([result()], frame),
    )
    asyncio.run(session.run())
    frame()

    supervising = [
        i for i in seen if isinstance(i, StateChanged) and i.state is AgentState.SUPERVISING
    ]
    assert supervising
    assert supervising[0].topic == SUPERVISING_TOPIC
    assert "send" in SUPERVISING_TOPIC


def test_a_lead_with_no_workers_never_claims_to_be_supervising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The state is about the wait, not about being a lead. A solo session whose turn
    ends goes straight to AWAITING_INPUT, and a spurious SUPERVISING there would
    tell the operator to expect an answer that has nothing to arrive from.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="alone")
    seen: list[object] = []

    def frame() -> None:
        seen.extend(bridge.drain())

    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _FakeClient([result()], frame),
    )
    asyncio.run(session.run())
    frame()

    states = _states_of(session, seen)
    assert AgentState.SUPERVISING not in states
    assert AgentState.AWAITING_INPUT in states


# -- containment, and a sandbox that fails to start --------------------------------


def test_an_uncontained_launch_is_handed_no_settings_at_all() -> None:
    """
    None has to reach the transport as an absent flag, not as a value. It does:
    ``_build_settings_value`` branches on ``settings is not None`` and returns before
    it can serialise anything, so a launch that asks for no containment builds the
    argv it built before the field existed.
    """
    options = AgentSession(Bridge(), task="t")._options()

    assert options.settings is None
    assert options.sandbox is None


def test_the_containment_configuration_reaches_the_settings_field_verbatim() -> None:
    from pptmstr.gate.sandbox import containment_settings

    raw = containment_settings()
    options = AgentSession(Bridge(), task="t", containment=raw)._options()

    # Verbatim, not re-serialised: the string is the only form three of §8's keys have,
    # since the SDK's types cannot express them and a round trip through them would
    # drop exactly those.
    assert options.settings == raw


def test_the_typed_sandbox_field_is_left_unset_so_the_containment_survives() -> None:
    """
    The load-bearing assertion is not ``sandbox is None`` -- that is its default and a
    test of it passes whatever this session does. It is that the settings value the
    transport actually builds from these options still carries §8's four keys.

    ``_build_settings_value`` assigns rather than merges, and
    ``containment_settings()`` emits exactly one top-level key, so a session that set
    the typed field as well would arrive here having silently deleted all four.
    """
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    from pptmstr.gate.sandbox import containment_settings

    options = AgentSession(Bridge(), task="t", containment=containment_settings())._options()
    assert options.sandbox is None

    built = SubprocessCLITransport("", options)._build_settings_value()
    assert built is not None
    sandbox = json.loads(built)["sandbox"]
    assert sandbox["failIfUnavailable"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    assert sandbox["autoAllowBashIfSandboxed"] is False
    assert sandbox["network"]["strictAllowlist"] is True


def test_the_clis_error_stream_is_piped_into_the_transcript() -> None:
    """
    Driven through the callback the options actually carry, not through the method by
    name: the transport pipes stderr only when ``options.stderr`` is set, so a handler
    nothing is wired to would leave the warning on the terminal exactly as before.
    """
    session = AgentSession(Bridge(), task="t")
    callback = session._options().stderr
    assert callback is not None

    callback("bwrap: command not found; continuing without sandbox")

    assert "bwrap: command not found" in session.transcript.text()
    kinds = {segment.kind for segment in session.transcript.segments()}
    assert kinds == {SegmentKind.ERROR}


def test_the_error_stream_is_piped_even_when_nothing_is_contained() -> None:
    """
    Deliberately unconditional. A diagnostic the operator cannot see is a property of
    this application rather than of the containment configuration, and the launch most
    likely to produce one is the launch that asked for containment and did not get it
    -- which from here is indistinguishable from a launch that asked for none.
    """
    assert AgentSession(Bridge(), task="t")._options().stderr is not None


def test_consecutive_diagnostics_stay_on_their_own_lines() -> None:
    """
    The transport hands over rstripped lines and drops the empty ones, so nothing
    upstream restores the separator. ERROR segments coalesce, so a missing newline
    would run a whole run of diagnostics into one unreadable line.
    """
    session = AgentSession(Bridge(), task="t")
    callback = session._options().stderr
    assert callback is not None

    callback("first")
    callback("second")

    assert session.transcript.text() == "first\nsecond\n"


def test_the_transport_delivers_whole_lines_to_the_callback() -> None:
    """
    ``_stderr_line``'s docstring asserts three facts about the SDK: the stream is
    framed into lines, each is rstripped, and empty ones are dropped. It restores the
    newline on that basis, so the assertion is load-bearing rather than descriptive.

    Driven through the transport's own ``_handle_stderr`` against a stand-in stream,
    because no part of those three is visible from the callback's own arguments -- a
    test that called the callback directly would pass just as well against a transport
    that handed over raw 64KiB chunks.
    """
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    session = AgentSession(Bridge(), task="t")
    transport = SubprocessCLITransport("", session._options())

    class _Chunks:
        """Arbitrary chunk boundaries, which is what anyio's stream actually yields."""

        async def __aiter__(self) -> AsyncIterator[str]:
            for chunk in ("bwrap: command ", "not found\n\nrunning unsandboxed\n"):
                yield chunk

    transport._stderr_stream = _Chunks()  # type: ignore[assignment]
    asyncio.run(transport._handle_stderr())

    assert session.transcript.text() == "bwrap: command not found\nrunning unsandboxed\n"


# -- the gate's policy (2026-09-03 §5, §7, §8) -------------------------------------
#
# tests/test_approval.py already establishes what each policy classifies. These are
# about the wire: that a policy set on a session is the one the gate measures with,
# for the root agent and for its sub-agents, and that the sub-agent cap stays ahead
# of it.


def _spy_on_classify(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Policy]]:
    """
    Record (tool_name, policy) for every classification the gate makes, answering
    exactly as the real classifier does.

    Delegating rather than returning a canned Disposition is what lets these tests
    assert the decision as well as the argument: a gate that passed the policy and
    then ignored the answer would satisfy the argument assertion on its own.
    """
    from pptmstr import driver as driver_mod
    from pptmstr.gate.classify import classify

    seen: list[tuple[str, Policy]] = []
    real = classify

    def spy(
        tool_name: str,
        tool_input: Mapping[str, Any],
        policy: Policy = Policy.STRICT,
        **scope: str | None,
    ) -> Disposition:
        seen.append((tool_name, policy))
        return real(tool_name, tool_input, policy, **scope)

    monkeypatch.setattr(driver_mod, "classify", spy)
    return seen


def _headless_bash(
    session: AgentSession, agent_id: str | None = None
) -> PreToolUseHookSpecificOutput:
    """
    One Bash call through the real gate path, with no operator attached.

    Headless is what makes the decision readable without a bridge and an approver:
    a Bash call the policy does not release is denied for want of an operator rather
    than parked, so allow-versus-deny is exactly the policy's answer.
    """
    return _decision(
        asyncio.run(
            session._pre_tool_use(_gate_input("Bash", {"command": "ls"}, agent_id), None, CTX)
        )
    )


def test_a_session_that_names_no_policy_is_measured_against_strict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The OFF path, and §5 calls it the whole of the OFF-path evidence: a session built
    the way every caller builds one today reaches the classifier with STRICT.
    """
    seen = _spy_on_classify(monkeypatch)
    session = AgentSession(Bridge(), task="lead", interactive=False)

    assert _headless_bash(session)["permissionDecision"] == "deny"
    assert seen == [("Bash", Policy.STRICT)]


def test_the_policy_a_session_was_built_with_reaches_the_classifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The thing nothing pinned before: every classify call site passed two positional
    arguments, so a policy could be correct and still be measured against nothing.
    """
    seen = _spy_on_classify(monkeypatch)
    session = AgentSession(Bridge(), task="lead", policy=Policy.AUTONOMOUS, interactive=False)

    assert _headless_bash(session)["permissionDecision"] == "allow"
    assert seen == [("Bash", Policy.AUTONOMOUS)]


def test_a_sub_agent_is_under_its_sessions_policy_deliberately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    §8 inverts 2026-08-11 §4's "sub-agents do not inherit it" for this dial, on the
    reasoning that containment is per CLI process and sub-agents share the parent's.

    Named here because one AgentSession serves every sub-agent's PreToolUse, so the
    behaviour would be the same if it were an accident of where the field is stored.
    `_policy_for` takes the agent_id and declines to branch on it; this is the test
    that says so out loud.
    """
    seen = _spy_on_classify(monkeypatch)
    session = AgentSession(Bridge(), task="lead", policy=Policy.AUTONOMOUS, interactive=False)

    assert _headless_bash(session, agent_id="agent-qa")["permissionDecision"] == "allow"
    assert seen == [("Bash", Policy.AUTONOMOUS)]


def test_a_sub_agent_of_a_strict_session_is_strict_too(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Inheritance is the session's policy whichever one it is, not a release valve that
    only ever widens. Without this the test above passes against a gate that hands
    sub-agents AUTONOMOUS unconditionally.
    """
    seen = _spy_on_classify(monkeypatch)
    session = AgentSession(Bridge(), task="lead", interactive=False)

    assert _headless_bash(session, agent_id="agent-qa")["permissionDecision"] == "deny"
    assert seen == [("Bash", Policy.STRICT)]


def test_the_cap_refuses_a_spawn_before_any_policy_is_consulted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    §7's ordering invariant, pinned against the policy rather than against parking:
    the cap is the one bound a policy cannot widen, and it is only that because the
    deny sits ahead of classify rather than inside it.

    The existing cap tests would all pass with the two swapped -- the call is denied
    either way -- so the assertion that carries this one is that the classifier was
    never asked.
    """
    seen = _spy_on_classify(monkeypatch)
    session = AgentSession(
        Bridge(), task="lead", policy=Policy.AUTONOMOUS, subagent_cap=1, interactive=False
    )
    asyncio.run(_fire_start(session, "a-1"))

    spec = _decision(
        asyncio.run(
            session._pre_tool_use(_gate_input("Agent", {"subagent_type": "builder"}), None, CTX)
        )
    )

    assert spec["permissionDecision"] == "deny"
    assert "cap is 1" in spec["permissionDecisionReason"]
    assert seen == []


def _drain_spawns(bridge: Bridge) -> list[AgentSpawned]:
    from pptmstr.intents import AgentSpawned

    for _ in range(200):
        spawns = [i for i in bridge.drain() if isinstance(i, AgentSpawned)]
        if spawns:
            return spawns
        time.sleep(0.005)
    return []


def test_the_announce_carries_the_policy_the_gate_will_apply() -> None:
    """
    The record and the gate read the same attribute, asserted together on one session
    so they cannot be right separately and disagree. An operator supervising several
    sessions has only the record to tell which are under-gated; a record saying STRICT
    beside a gate auto-approving Bash is the failure §6.3 exists to prevent, and it is
    invisible from either half alone.

    `AgentSession` can hold the policy and `announce` can still omit it -- "plumbed
    through" and "works end to end" are different claims (STYLE.md §2).
    """
    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, "t", policy=Policy.AUTONOMOUS, interactive=False)
        session.announce()
        spawns = _drain_spawns(bridge)
    finally:
        bridge.stop()

    store = Store()
    for intent in spawns:
        store.apply(intent)

    assert store.snapshot().nodes[session.node_id].policy is Policy.AUTONOMOUS
    assert _headless_bash(session)["permissionDecision"] == "allow"


def test_a_session_that_names_no_policy_announces_strict() -> None:
    """
    The default path, which the AUTONOMOUS case alone cannot distinguish from an
    announce that hard-codes the wider value.
    """
    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, "t", interactive=False)
        session.announce()
        spawns = _drain_spawns(bridge)
    finally:
        bridge.stop()

    assert [s.policy for s in spawns] == [Policy.STRICT]


# -- the autonomous policy: nothing parks, and writes stay in the region -------


def _autonomous(tmp_path: Path, **kwargs: Any) -> AgentSession:
    """
    A session under the autonomous policy with an operator attached.

    ``interactive=True`` is the whole point of the helper and not a default taken
    by accident: headless already denies everything that needs approval, so a
    no-park claim measured on a headless session would pass against a gate that
    had no autonomous branch at all.
    """
    kwargs.setdefault("cwd", str(tmp_path))
    return AgentSession(Bridge(), task="lead", policy=Policy.AUTONOMOUS, interactive=True, **kwargs)


def _gate(
    session: AgentSession,
    tool_name: str,
    tool_input: dict[str, Any],
    agent_id: str | None = None,
) -> PreToolUseHookSpecificOutput:
    return _decision(
        asyncio.run(session._pre_tool_use(_gate_input(tool_name, tool_input, agent_id), None, CTX))
    )


def _forbid_parking(monkeypatch: pytest.MonkeyPatch) -> None:
    async def explode(*args: Any, **kwargs: Any) -> None:
        raise AssertionError(f"the gate parked: {args!r}")

    monkeypatch.setattr(AgentSession, "_park", explode)


def test_nothing_parks_under_the_autonomous_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The invariant rather than an example. Every name this build classifies, plus
    names it does not: a future SDK tool, an MCP tool from a server it has never
    seen, a bus name this build does not have, and the empty string.

    A park here is not a degraded mode. `APPROVAL_TIMEOUT_S` is six hours and the
    CLI is blocked on the hook's answer for all of it, so one reachable path makes
    the session hang rather than run unattended -- which is why this enumerates the
    sets instead of sampling them, and reads them off `gate.tools` so a tool added
    there is swept in without anyone remembering to add it here.
    """
    from pptmstr.gate.tools import AUTO, BUS_AUTO, REVIEW

    _forbid_parking(monkeypatch)
    session = _autonomous(tmp_path)
    names = [
        *sorted(AUTO | REVIEW | BUS_AUTO),
        "SomeFutureTool",
        "mcp__other_server__do_thing",
        "mcp__pptmstr__invent_a_task",
        "",
    ]

    for name in names:
        # An inside-the-region path so the write tools are answered by the policy
        # rather than by the confinement; either answer is a decision, and this way
        # the allow half of the sweep is exercised too.
        args = {"file_path": str(tmp_path / "f.py"), "notebook_path": str(tmp_path / "n.ipynb")}
        assert _gate(session, name, args)["permissionDecision"] in ("allow", "deny"), name


def test_an_unrecognised_tool_is_denied_for_the_mode_not_for_a_missing_operator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The two ways to have no reviewer say different things on purpose. "No operator
    is attached" tells an agent the deployment was wrong and the same call would
    have run elsewhere; under this mode the operator is attached and has said in
    advance that they will not be asked, so the agent should stop looking for a
    human and pick another tool.
    """
    _forbid_parking(monkeypatch)
    spec = _gate(_autonomous(tmp_path), "SomeFutureTool", {})

    assert spec["permissionDecision"] == "deny"
    reason = spec["permissionDecisionReason"]
    assert "unattended by choice" in reason
    assert "retrying will not change that" in reason
    assert "no operator is attached" not in reason


def test_a_strict_session_with_an_operator_still_parks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The ordering the new branch could have broken by sitting one line too early:
    STRICT with an operator attached is still a park, and the autonomous deny is
    reached only under the autonomous policy.
    """
    parked: list[str] = []

    async def record(self: Any, tool_name: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        parked.append(tool_name)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny"}}

    monkeypatch.setattr(AgentSession, "_park", record)
    session = AgentSession(Bridge(), task="lead", cwd=str(tmp_path), interactive=True)

    _gate(session, "Write", {"file_path": str(tmp_path / "a.py"), "content": "x"})

    assert parked == ["Write"]


def test_an_auto_approved_write_inside_the_region_runs(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    spec = _gate(
        _autonomous(tmp_path), "Write", {"file_path": str(tmp_path / "pkg" / "a.py"), "content": ""}
    )

    assert spec["permissionDecision"] == "allow"


def test_a_relative_write_is_measured_from_the_sessions_directory(tmp_path: Path) -> None:
    """
    A relative ``file_path`` means the agent's directory, not pptmstr's. Resolving
    it against this process's cwd would measure the write against the wrong tree
    and answer no for an ordinary in-region write -- or yes for an escape, if the
    two directories happened to nest the other way.
    """
    session = _autonomous(tmp_path)

    assert _gate(session, "Write", {"file_path": "a.py"})["permissionDecision"] == "allow"
    assert _gate(session, "Write", {"file_path": "../a.py"})["permissionDecision"] == "deny"


def test_a_write_outside_the_region_is_denied_and_told_where_the_region_is(
    tmp_path: Path,
) -> None:
    outside = tmp_path.parent / "elsewhere.py"
    spec = _gate(_autonomous(tmp_path / "work"), "Write", {"file_path": str(outside)})

    assert spec["permissionDecision"] == "deny"
    # The path it may not write and the region it may are both named: a refusal
    # that says only "denied" is one the agent answers by trying a variation.
    assert str(outside) in spec["permissionDecisionReason"]
    assert str(tmp_path / "work") in spec["permissionDecisionReason"]


@pytest.mark.parametrize("policy", list(Policy))
def test_a_refused_read_of_a_link_names_the_peer_tools(tmp_path: Path, policy: Policy) -> None:
    """
    classify's DENY carries no reason, and the generic sentence would leave an agent
    refused a link's log to try another path. The refusal it receives is the gate's
    own, which names the tool that does read a link, on every rung and for an
    operator who is attached as well.
    """
    from pptmstr.channels import log as channel_log

    message = channel_log.root() / "brand" / "link-1" / "messages" / "m1.json"
    message.parent.mkdir(parents=True, exist_ok=True)
    message.write_text("{}\n", encoding="utf-8")
    session = AgentSession(
        Bridge(), task="lead", policy=policy, interactive=True, cwd=str(tmp_path)
    )

    spec = _gate(session, "Read", {"file_path": str(message)})

    assert spec["permissionDecision"] == "deny"
    assert "read_peer_messages" in spec["permissionDecisionReason"]
    assert str(channel_log.root()) in spec["permissionDecisionReason"]
    assert "not permitted by policy" not in spec["permissionDecisionReason"]


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize(
    ("tool", "key", "args"),
    [
        ("Write", "file_path", {"content": "x"}),
        ("Edit", "file_path", {"old_string": "a", "new_string": "b"}),
        ("NotebookEdit", "notebook_path", {"new_source": "x"}),
    ],
)
def test_a_refused_write_into_a_link_names_the_peer_tools(
    tmp_path: Path, policy: Policy, tool: str, key: str, args: dict[str, Any]
) -> None:
    """
    The write half of the read test above: a write tool aimed at a link's log is
    refused with ``channels_written``'s reason, which says pptmstr writes a link
    only through send_to_peer, and never with the generic sentence an agent
    answers by trying another path. Every rung, an operator attached.
    """
    from pptmstr.channels import log as channel_log

    message = channel_log.root() / "brand" / "link-1" / "messages" / "m1.json"
    message.parent.mkdir(parents=True, exist_ok=True)
    message.write_text("{}\n", encoding="utf-8")
    session = AgentSession(
        Bridge(), task="lead", policy=policy, interactive=True, cwd=str(tmp_path)
    )

    spec = _gate(session, tool, {key: str(message), **args})

    assert spec["permissionDecision"] == "deny"
    reason = spec["permissionDecisionReason"]
    assert "send_to_peer" in reason and "read_peer_messages" in reason
    assert str(channel_log.root()) in reason
    assert "not permitted by policy" not in reason
    assert message.read_text(encoding="utf-8") == "{}\n"


def test_any_other_denial_keeps_the_policy_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    channels_read is the only DENY classify gives today; a DENY from anywhere else
    says exactly what it said before, and not a reason borrowed from the link rule.
    """
    from pptmstr import driver as driver_mod

    monkeypatch.setattr(driver_mod, "classify", lambda *args, **kwargs: Disposition.DENY)

    spec = _gate(_autonomous(tmp_path), "Read", {"file_path": str(tmp_path / "a.py")})

    assert spec["permissionDecision"] == "deny"
    assert spec["permissionDecisionReason"].endswith("\n----\nRead is not permitted by policy")


def test_a_symlink_out_of_the_region_is_followed(tmp_path: Path) -> None:
    """
    The escape that a string comparison misses. The link is inside the region by
    every spelling test; what it names is not, and the write lands where it points.
    """
    region = tmp_path / "work"
    region.mkdir()
    (tmp_path / "outside").mkdir()
    (region / "door").symlink_to(tmp_path / "outside")

    spec = _gate(_autonomous(region), "Write", {"file_path": str(region / "door" / "a.py")})

    assert spec["permissionDecision"] == "deny"


def test_a_sibling_named_after_the_region_is_not_inside_it(tmp_path: Path) -> None:
    """
    ``/src/proj-scratch`` has ``/src/proj`` as a string prefix and is a different
    tree. ``lies_inside_checkout`` compares components, and this is the test that
    says the gate uses it rather than a prefix of its own.
    """
    region = tmp_path / "proj"
    region.mkdir()
    (tmp_path / "proj-scratch").mkdir()

    spec = _gate(_autonomous(region), "Write", {"file_path": str(tmp_path / "proj-scratch" / "a")})

    assert spec["permissionDecision"] == "deny"


def test_a_home_relative_write_is_expanded_before_it_is_measured(tmp_path: Path) -> None:
    """
    ``~/x`` is not an absolute path, so joining it to the region unexamined would
    place it in a directory literally named ``~`` inside the region and allow it.
    Whether the write tool expands it is the CLI's business; the gate cannot afford
    to be the one that assumed it does not.
    """
    spec = _gate(_autonomous(tmp_path), "Write", {"file_path": "~/escaped.py"})

    assert spec["permissionDecision"] == "deny"


def test_a_path_the_filesystem_cannot_place_is_refused(tmp_path: Path) -> None:
    """
    A symlink loop leaves the filesystem unable to say where the path is. This is
    the one case where ``lies_inside_checkout`` answers *inside* -- fail-closed for
    the question of whether pptmstr's own source is exposed, fail-open for this one
    -- so the gate resolves first and refuses a path with no location, rather than
    taking an answer pointing the wrong way.
    """
    region = tmp_path / "work"
    region.mkdir()
    (region / "a").symlink_to(region / "b")
    (region / "b").symlink_to(region / "a")

    spec = _gate(_autonomous(region), "Write", {"file_path": str(region / "a")})

    assert spec["permissionDecision"] == "deny"


def test_a_write_tool_whose_target_cannot_be_read_is_refused(tmp_path: Path) -> None:
    """
    Fail closed on the case the confinement exists for: a released write tool whose
    destination this build cannot extract cannot be shown to write inside the
    region, and "cannot be shown" has to mean no.
    """
    spec = _gate(_autonomous(tmp_path), "Write", {"content": "x"})

    assert spec["permissionDecision"] == "deny"
    assert "no readable target path" in spec["permissionDecisionReason"]


def test_notebook_edit_is_measured_on_its_own_argument_name(tmp_path: Path) -> None:
    """
    ``NotebookEdit`` names its target ``notebook_path`` where the other three use
    ``file_path``. A confinement that read one key would let this one through, and
    it is in the released set with the others.
    """
    session = _autonomous(tmp_path)
    inside = {"notebook_path": str(tmp_path / "n.ipynb")}
    outside = {"notebook_path": str(tmp_path.parent / "n.ipynb")}

    assert _gate(session, "NotebookEdit", inside)["permissionDecision"] == "allow"
    assert _gate(session, "NotebookEdit", outside)["permissionDecision"] == "deny"


def test_a_sub_agents_write_is_measured_against_the_sessions_region(tmp_path: Path) -> None:
    """
    One `AgentSession` serves every sub-agent's PreToolUse, so the region is the
    session's for every node it gates. A sub-agent inherits `cwd` in the store too,
    but the gate does not read the record -- inheritance there and confinement here
    are separate mechanisms and this pins the one that refuses the write.
    """
    session = _autonomous(tmp_path)
    outside = {"file_path": str(tmp_path.parent / "a.py")}

    assert _gate(session, "Write", outside, "agent-qa")["permissionDecision"] == "deny"


def test_the_region_is_the_sessions_cwd_and_not_its_reporting_base(tmp_path: Path) -> None:
    """
    `cwd` and `session_base` are the same directory for a session launched today,
    so only a session built with them apart can say which one the gate uses. It
    must be `cwd`: that is where the CLI runs, and so the region the sandbox bounds
    `Bash` to. `session_base` is the units a write is *reported* in, and a
    book-keeping choice may not decide what may be written.
    """
    work = tmp_path / "work"
    work.mkdir()
    reporting = tmp_path / "reported"
    reporting.mkdir()
    session = _autonomous(work, session_base=str(reporting))

    assert _gate(session, "Write", {"file_path": str(work / "a")})["permissionDecision"] == "allow"
    assert (
        _gate(session, "Write", {"file_path": str(reporting / "a")})["permissionDecision"] == "deny"
    )


def test_bash_is_left_to_the_sandbox(tmp_path: Path) -> None:
    """
    The confinement covers the four tools that run inside the CLI process, and
    stops there. `Bash` is bounded by the CLI's own sandbox, whose writable region
    is the same directory -- and classifying the contents of a command was closed
    by `planning/2026-09-03` §3 on the ground that the parser becomes the security
    property. A gate that half-read commands would be that parser.
    """
    spec = _gate(_autonomous(tmp_path), "Bash", {"command": f"touch {tmp_path.parent}/x"})

    assert spec["permissionDecision"] == "allow"


def test_a_strict_session_is_not_measured_against_a_region(tmp_path: Path) -> None:
    """
    The OFF path stays what it was. A `Write` outside the directory under STRICT is
    refused for the reason it has always been refused -- there is nobody to approve
    it -- and not by the new confinement, which never runs because no write tool
    reaches the auto-approve branch under STRICT.
    """
    session = AgentSession(Bridge(), task="lead", cwd=str(tmp_path), interactive=False)

    spec = _gate(session, "Write", {"file_path": str(tmp_path.parent / "a.py")})

    assert spec["permissionDecision"] == "deny"
    assert "no operator is attached" in spec["permissionDecisionReason"]


def _briefing_spy(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    """
    Record the policy each prompt builder is called with, answering as the real one
    does. A spy rather than a comparison of the two texts: `lead_briefing` is free
    to make the same text for both policies -- it does exactly that for a template
    with no roles -- and a test comparing outputs would then pass against a session
    that passed the wrong policy, or none.

    Whether the session said it is contained is recorded beside it, under
    ``contained``: one entry for each call of either builder, in call order. The
    grants it was handed are recorded the same way under ``grants``.
    ``interactive`` is passed through unrecorded.
    """
    from pptmstr import driver as driver_mod
    from pptmstr.templates import lead_briefing, worker_prompt

    seen: dict[str, list[Any]] = {
        "lead": [],
        "worker": [],
        "contained": [],
        "grants": [],
        "from_request": [],
    }
    real_lead, real_worker = lead_briefing, worker_prompt

    def lead(
        template: WorkTemplate,
        policy: Policy = Policy.STRICT,
        contained: bool = False,
        grants: Sequence[Grant] = (),
        from_request: bool = False,
        subagent_cap: int | None = None,
        interactive: bool = True,
    ) -> str:
        seen["lead"].append(policy)
        seen["contained"].append(contained)
        seen["grants"].append(tuple(grants))
        seen["from_request"].append(from_request)
        return real_lead(
            template,
            policy,
            contained,
            grants,
            from_request=from_request,
            subagent_cap=subagent_cap,
            interactive=interactive,
        )

    def worker(
        role: Role,
        brief: str | None = None,
        policy: Policy = Policy.STRICT,
        contained: bool = False,
        grants: Sequence[Grant] = (),
        interactive: bool = True,
    ) -> str:
        seen["worker"].append(policy)
        seen["contained"].append(contained)
        seen["grants"].append(tuple(grants))
        return real_worker(role, brief, policy, contained, grants, interactive=interactive)

    monkeypatch.setattr(driver_mod, "lead_briefing", lead)
    monkeypatch.setattr(driver_mod, "worker_prompt", worker)
    return seen


def _two_role_team() -> WorkTemplate:
    return WorkTemplate(
        name="t",
        description="d",
        lead_prompt="p",
        roles=(
            Role(name="builder", description="d", prompt="p"),
            Role(name="reviewer", description="d", prompt="p"),
        ),
    )


def test_the_session_prompts_are_built_under_the_policy_the_gate_applies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The prompt and the gate have to agree about who is watching. Under AUTONOMOUS
    nothing parks and no message reaches a person, and an agent told otherwise
    writes for an audience that does not exist -- or waits for a reply a human was
    supposed to prompt. Both halves of the team are covered because a worker never
    reads the lead's briefing: `worker_prompt` is what a builder is told, and it is
    builders that hit the write-region denial.
    """
    seen = _briefing_spy(monkeypatch)
    session = AgentSession(
        Bridge(), task="lead", template=_two_role_team(), policy=Policy.AUTONOMOUS
    )

    session._system_prompt()
    session._team()

    assert seen["lead"] == [Policy.AUTONOMOUS]
    assert seen["worker"] == [Policy.AUTONOMOUS, Policy.AUTONOMOUS]


def test_a_session_that_names_no_policy_is_briefed_as_strict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The default path, which the AUTONOMOUS case alone cannot distinguish from a
    wiring that hands both prompt builders whatever value is to hand.
    """
    seen = _briefing_spy(monkeypatch)
    session = AgentSession(Bridge(), task="lead", template=_two_role_team())

    session._system_prompt()
    session._team()

    assert seen["lead"] == [Policy.STRICT]
    assert seen["worker"] == [Policy.STRICT, Policy.STRICT]


def test_a_path_the_os_will_not_accept_is_refused_rather_than_raised(tmp_path: Path) -> None:
    """
    An embedded NUL raises `ValueError` from `Path.resolve`, and every path here
    was written by a model. An exception out of the gate leaves `PreToolUse`
    raising into the CLI's hook machinery, and what that does with a hook that
    raised is unmeasured -- so the string that cannot be a path is refused here,
    where the answer is this gate's to choose.
    """
    spec = _gate(_autonomous(tmp_path), "Write", {"file_path": str(tmp_path / "a\0b")})

    assert spec["permissionDecision"] == "deny"


# -- the policy and the sandbox start together or not at all ------------------


def test_the_pair_is_checked_for_absence_at_every_combination() -> None:
    """
    Three combinations and only one of them refuses. The two that pass are what
    makes this a check on the pair rather than a check on the policy: an
    autonomous session with containment starts, and so does an ordinary one
    without it, which is every session this application has ever run.
    """
    contained = SANDBOX
    assert AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS)._uncontained_autonomy()
    assert (
        AgentSession(
            Bridge(), "t", policy=Policy.AUTONOMOUS, containment=contained
        )._uncontained_autonomy()
        is None
    )
    assert AgentSession(Bridge(), "t")._uncontained_autonomy() is None
    assert AgentSession(Bridge(), "t", containment=contained)._uncontained_autonomy() is None


def test_an_uncontained_autonomous_session_refuses_to_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The wiring, and the half that matters: the predicate is worth nothing if the
    session starts anyway. `ClaudeSDKClient` is replaced with something that raises
    on construction, so "no CLI was spawned" is asserted rather than inferred from
    the absence of a subprocess in a test that never had one.

    The refusal is reported the way every other fatal here is -- a FAILED record
    carrying the reason, and the reason on the transcript -- because an operator
    who ticked the box is owed the refusal in the place they are looking.
    """

    def explode(**_: Any) -> None:
        raise AssertionError("an uncontained autonomous session spawned a CLI")

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", explode)
    bridge = Bridge()
    session = AgentSession(bridge, "t", policy=Policy.AUTONOMOUS)

    asyncio.run(session.run())

    store = Store()
    store.apply_all(bridge.drain())
    record = store.snapshot().nodes[session.node_id]
    assert record.state is AgentState.FAILED
    assert "no containment" in (record.error or "")
    assert "no containment" in session.transcript.text()


def test_a_contained_autonomous_session_is_not_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    The other direction, which the refusal alone cannot distinguish from a guard
    that refuses the policy outright. This one reaches the client.

    Given a directory of its own: with none, the session's directory is this
    process's, which is pptmstr's checkout whenever the suite is run from it, and
    that is refused for its own reason.
    """
    reached: list[bool] = []

    def explode(**_: Any) -> None:
        reached.append(True)
        raise RuntimeError("stop here")

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", explode)
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(tmp_path)
    )

    asyncio.run(session.run())

    assert reached == [True]


# -- the own-checkout refusal, asked at the start and not only at the launch --------


def _spawn_recorder(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """
    Stand in for the SDK client, whose construction is the spawn.
    """
    spawned: list[bool] = []

    def client(**_: Any) -> None:
        spawned.append(True)
        raise RuntimeError("stop here")

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", client)
    return spawned


def _stand_in_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    checkout = tmp_path / "pptmstr-src"
    (checkout / "pptmstr").mkdir(parents=True)
    monkeypatch.setattr("pptmstr.driver.OWN_CHECKOUT", str(checkout))
    return checkout


def _started_state(session: AgentSession) -> tuple[AgentState, str]:
    asyncio.run(session.run())
    store = Store()
    store.apply_all(session.bridge.drain())
    record = store.snapshot().nodes[session.node_id]
    return record.state, record.error or ""


def test_the_drivers_own_checkout_is_the_one_the_launcher_refuses() -> None:
    """
    Two derivations of one directory, on purpose: the driver may not import the
    launcher. If they part, the launcher refuses one tree and the start another.
    """
    from pptmstr import driver
    from pptmstr.ui import launcher

    assert driver.OWN_CHECKOUT == launcher.OWN_CHECKOUT


@pytest.mark.parametrize("where", ["root", "below", "link", "link-below"])
def test_an_autonomous_session_does_not_start_inside_pptmstrs_own_checkout(
    where: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Every spelling that leads in, the symlink being the one a string comparison
    answers no to. Refused as a failure the operator can read, and not started
    under some other rung.
    """
    checkout = _stand_in_checkout(tmp_path, monkeypatch)
    link = tmp_path / "proj"
    link.symlink_to(checkout, target_is_directory=True)
    cwd = {
        "root": checkout,
        "below": checkout / "pptmstr",
        "link": link,
        "link-below": link / "pptmstr",
    }[where]
    spawned = _spawn_recorder(monkeypatch)
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(cwd)
    )

    state, error = _started_state(session)

    assert spawned == []
    assert state is AgentState.FAILED
    assert "own checkout" in error and str(cwd) in error
    assert "own checkout" in session.transcript.text()
    assert session.policy is Policy.AUTONOMOUS


def test_an_autonomous_session_with_no_directory_is_judged_by_this_processs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    No cwd is the default launch and the CLI inherits this process's directory, so
    that is the directory the question is about.
    """
    checkout = _stand_in_checkout(tmp_path, monkeypatch)
    monkeypatch.chdir(checkout)
    spawned = _spawn_recorder(monkeypatch)

    state, _ = _started_state(
        AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX)
    )

    assert spawned == []
    assert state is AgentState.FAILED


def test_an_autonomous_session_whose_directory_cannot_be_located_does_not_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stand_in_checkout(tmp_path, monkeypatch)
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    spawned = _spawn_recorder(monkeypatch)

    state, error = _started_state(
        AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(loop))
    )

    assert spawned == []
    assert state is AgentState.FAILED
    assert "cannot be resolved" in error


def test_a_sibling_named_after_the_checkout_is_not_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = _stand_in_checkout(tmp_path, monkeypatch)
    sibling = checkout.with_name(checkout.name + "-scratch")
    sibling.mkdir()
    spawned = _spawn_recorder(monkeypatch)

    asyncio.run(
        AgentSession(
            Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(sibling)
        ).run()
    )

    assert spawned == [True]


def test_a_session_that_parks_its_writes_may_start_inside_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Working on pptmstr with pptmstr is the ordinary case and every write there is
    put to the operator. Only the rung that stops asking is refused, contained or
    not.
    """
    checkout = _stand_in_checkout(tmp_path, monkeypatch)
    spawned = _spawn_recorder(monkeypatch)

    asyncio.run(AgentSession(Bridge(), "t", cwd=str(checkout)).run())
    asyncio.run(AgentSession(Bridge(), "t", cwd=str(checkout), containment=SANDBOX).run())

    assert spawned == [True, True]


def test_the_directory_is_resolved_afresh_each_time_it_is_asked_about(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The hazard is an answer kept from before the directory moved. One session, one
    string, asked before and after the string is re-pointed.
    """
    checkout = _stand_in_checkout(tmp_path, monkeypatch)
    sub = tmp_path / "proj" / "sub"
    sub.mkdir(parents=True)
    session = AgentSession(
        Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX, cwd=str(sub)
    )
    assert session._own_checkout_refusal() is None

    sub.rmdir()
    sub.symlink_to(checkout, target_is_directory=True)

    assert session._own_checkout_refusal() is not None


def test_a_padded_path_cannot_smuggle_an_absolute_target_into_the_region(
    tmp_path: Path,
) -> None:
    """
    Escape A. `Path(" /etc/passwd")` is *relative* -- its first component is a
    space -- so an absolute-looking target with a leading space joined the region
    and resolved inside it.

    Refused rather than stripped, and the difference is the whole point: stripping
    here names one file and the CLI names whichever its own reading produces, and
    nothing has measured that the two agree. A spelling two readers resolve
    differently is a spelling containment cannot be shown for, which is the rule
    this function already applies to everything else it cannot place.
    """
    session = _autonomous(tmp_path)
    padded = f" {tmp_path.parent}/escaped.txt"

    spec = _gate(session, "Write", {"file_path": padded})

    assert spec["permissionDecision"] == "deny"
    assert "whitespace" in spec["permissionDecisionReason"]


@pytest.mark.parametrize("pad", [" ", "\t", "\n", "\xa0", "  "])
def test_no_padding_character_gets_a_different_answer(pad: str, tmp_path: Path) -> None:
    """
    The class rather than the character. The reviewer found the space; the rule is
    that a target whose spelling is not its own stripped form is refused, and these
    are the paddings `str.strip` removes -- including the non-breaking space, which
    a reader would not see at all.
    """
    session = _autonomous(tmp_path)

    inside = _gate(session, "Write", {"file_path": f"{pad}{tmp_path}/a.txt"})
    trailing = _gate(session, "Write", {"file_path": f"{tmp_path}/a.txt{pad}"})

    assert inside["permissionDecision"] == "deny", pad
    assert trailing["permissionDecision"] == "deny", pad


def test_a_decoy_argument_cannot_answer_for_the_key_the_tool_acts_on(tmp_path: Path) -> None:
    """
    Escape B, at the gate. A `NotebookEdit` naming a harmless `file_path` inside
    the region and a `notebook_path` outside it was measured on the harmless one
    and allowed.
    """
    session = _autonomous(tmp_path)
    decoyed = {
        "file_path": str(tmp_path / "harmless.txt"),
        "notebook_path": str(tmp_path.parent / "escaped.ipynb"),
    }

    spec = _gate(session, "NotebookEdit", decoyed)

    assert spec["permissionDecision"] == "deny"
    assert "escaped.ipynb" in spec["permissionDecisionReason"]


def test_the_policy_a_denial_names_comes_through_the_one_function_that_decides_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    `_policy_for` is the single place a call's policy is decided, and its docstring
    says per-node scoping would be a change there and nowhere else. That was false
    while `_no_reviewer_reason` read the attribute directly: a per-node policy
    would have classified one way and refused the other.

    Scoping the spy to a node rather than asserting the deny text, because the two
    readers agree today and only a disagreement between them would show up in the
    text.
    """
    seen: list[str | None] = []
    real = AgentSession._policy_for

    def spy(self: AgentSession, agent_id: str | None) -> Policy:
        seen.append(agent_id)
        return real(self, agent_id)

    monkeypatch.setattr(AgentSession, "_policy_for", spy)
    session = _autonomous(tmp_path)

    spec = _gate(session, "SomeFutureTool", {}, "agent-qa")

    assert spec["permissionDecision"] == "deny"
    # Once for classify's policy and once for the refusal, both naming the node.
    assert seen == ["agent-qa", "agent-qa"]


# -- the CLI loads the bus and no other MCP server --------------------------------


def test_the_session_restricts_the_cli_to_the_servers_it_passes() -> None:
    """
    §8a item 4, which shipped unbuilt. Without this the CLI also loads whatever the
    operator's project `.mcp.json`, user settings and plugins name.

    What it guards is connect-time, not call-time. An external server's own tools
    park at `classify`'s fail-closed fallthrough under every policy, so the gate
    already covers those. An stdio server named in a config file is *spawned* by the
    CLI process, which `gate/sandbox.py` records as running outside the sandbox, and that
    happens before any tool call exists for the gate to see.

    Not policy-scoped, and that is the decision rather than an oversight: the spawn
    it prevents is one no rung of the ladder would otherwise catch.
    """
    session = AgentSession(Bridge(), task="lead")

    assert session._options().strict_mcp_config is True


def test_the_bus_is_passed_explicitly_so_the_restriction_keeps_it() -> None:
    """
    The pairing, asserted on one options object so the two cannot be right
    separately and disagree. `strict_mcp_config` keeps only what `mcp_servers`
    carries, so the flag without the bus is a session whose agents cannot reach the
    board -- which would present as a silent team rather than as an error.
    """
    from pptmstr.bus import SERVER_NAME

    options = AgentSession(Bridge(), task="lead")._options()

    assert options.strict_mcp_config is True
    assert isinstance(options.mcp_servers, dict)
    assert list(options.mcp_servers) == [SERVER_NAME]


def test_the_bus_reaches_the_argv_that_the_restriction_narrows_to() -> None:
    """
    The mechanism the comment in `_options` rests on, pinned against the installed
    SDK rather than quoted from its docstring: an in-process server is passed to the
    CLI through `--mcp-config` like any other, as `{"type": "sdk", ...}` with the
    instance stripped, and `--strict-mcp-config` keeps exactly what `--mcp-config`
    carried.

    Reaching into `_internal` is deliberate. This is the one claim in the pair that
    is about the SDK's behaviour rather than ours, and an SDK that stopped routing
    in-process servers through that flag would take the board silent with nothing
    else in this repository disagreeing. `cli_version.resolve_cli_path` reaches the
    same way and for the same reason.
    """
    import json

    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    from pptmstr import cli_version
    from pptmstr.bus import SERVER_NAME

    options = AgentSession(Bridge(), task="lead")._options()
    transport = SubprocessCLITransport(prompt="x", options=options)
    transport._cli_path = cli_version.resolve_cli_path()

    argv = transport._build_command()

    assert "--strict-mcp-config" in argv
    raw = flag_value(argv, "--mcp-config")
    assert raw is not None
    carried = json.loads(raw)["mcpServers"]
    assert list(carried) == [SERVER_NAME]
    # The live handler cannot cross a process boundary, so the SDK strips it and the
    # CLI reaches back over the control channel. A build that passed it would be
    # serialising a Python object into argv.
    assert "instance" not in carried[SERVER_NAME]


def test_an_admitted_connector_rides_the_restriction_instead_of_being_cut_by_it() -> None:
    """
    The way back in. `strict_mcp_config` keeps what `mcp_servers` carries, so naming
    a connector there is what restores it without widening anything -- the flag stays
    True and no unadmitted server loads.

    Asserted through argv rather than on the options object, because the claim is
    that the CLI receives it. The SDK's `McpServerConfig` union does not include
    `McpClaudeAIProxyServerConfig` (0.2.136), so `_mcp_servers` casts, and a cast
    that produced a shape the transport dropped would leave the operator with a
    connector they admitted and cannot use.
    """
    import json

    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    from pptmstr import cli_version
    from pptmstr.bus import SERVER_NAME
    from pptmstr.settings import McpConnector

    asana = McpConnector(name="claude.ai Asana", url="https://mcp.asana.com/v2/mcp", id="mcpsrv_x")
    options = AgentSession(Bridge(), task="lead", connectors=(asana,))._options()

    assert options.strict_mcp_config is True

    transport = SubprocessCLITransport(prompt="x", options=options)
    transport._cli_path = cli_version.resolve_cli_path()
    argv = transport._build_command()
    raw = flag_value(argv, "--mcp-config")
    assert raw is not None
    carried = json.loads(raw)["mcpServers"]

    assert sorted(carried) == sorted([SERVER_NAME, "claude.ai Asana"])
    assert carried["claude.ai Asana"] == {
        "type": "claudeai-proxy",
        "url": "https://mcp.asana.com/v2/mcp",
        "id": "mcpsrv_x",
    }


def test_a_session_with_no_admitted_connectors_carries_only_the_bus() -> None:
    """
    The default is unchanged. An operator who has admitted nothing gets exactly the
    session they got before this field existed, which is what makes the setting an
    opt-in rather than a behaviour change everyone pays for.
    """
    from pptmstr.bus import SERVER_NAME

    options = AgentSession(Bridge(), task="lead")._options()

    assert isinstance(options.mcp_servers, dict)
    assert list(options.mcp_servers) == [SERVER_NAME]


# -- a live policy change cannot produce the pair `run` refuses ---------------


def test_an_uncontained_session_cannot_be_widened_to_the_autonomous_rung() -> None:
    """
    The live route to the arrangement `run` refuses. The session is built the way
    every attended one is -- no containment -- and then asked for the rung whose
    Bash only the sandbox bounds. The refusal has to leave the policy where it
    was: a raise that came after the assignment would report the hazard and
    produce it in the same call.
    """
    for started_under in (Policy.STRICT, Policy.PERMISSIVE):
        session = AgentSession(Bridge(), "t", policy=started_under)

        with pytest.raises(UncontainedAutonomy, match="no containment"):
            session.set_policy(Policy.AUTONOMOUS)

        assert session.policy is started_under


def test_the_live_refusal_asks_the_rung_and_not_its_name() -> None:
    """
    The same predicate the start path uses, `gate.policy.requires_containment`, so a
    rung added later is refused or admitted here by the answer it already had to
    give there. Every rung is tried on an uncontained session and on a contained
    one; the contained column is what makes this a check on the pair rather than
    a ban on the rung.
    """
    for rung in Policy:
        uncontained = AgentSession(Bridge(), "t")
        if requires_containment(rung):
            with pytest.raises(UncontainedAutonomy):
                uncontained.set_policy(rung)
            assert uncontained.policy is Policy.STRICT
        else:
            uncontained.set_policy(rung)
            assert uncontained.policy is rung

        contained = AgentSession(Bridge(), "t", containment=SANDBOX)
        contained.set_policy(rung)
        assert contained.policy is rung


def test_narrowing_is_never_refused_whatever_the_session_was_started_with() -> None:
    """
    The guard is on one direction only. An operator reaching for "narrow to
    strict" must get it on every session, including the one arrangement the guard
    exists to prevent: an uncontained autonomous session is constructible (it is
    `run` that refuses it), and the way out of it cannot be behind the same check.
    """
    for policy in Policy:
        for containment in (None, SANDBOX):
            session = AgentSession(Bridge(), "t", policy=policy, containment=containment)

            session.revoke_policy()

            assert session.policy is Policy.STRICT


def test_an_empty_containment_string_is_no_containment() -> None:
    """
    The edge of the type. `containment` is a string and the SDK's transport adds
    `--settings` only for a truthy one, so `""` builds the same argv as `None`: no
    sandbox on the process. A guard that asked `is None` would pass it on both
    paths and the top rung would run uncontained with every check satisfied.

    The argv is read off the transport rather than assumed, so an SDK that began
    passing the empty string through would fail the first half here instead of
    leaving the second half pinning a refusal with no reason behind it.
    """
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    def argv(containment: str | None) -> list[str]:
        session = AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment=containment)
        transport = SubprocessCLITransport(prompt="t", options=session._options())
        transport._cli_path = "claude"
        return transport._build_command()

    assert not has_flag(argv(None), "--settings")
    assert not has_flag(argv(""), "--settings")
    assert flag_value(argv("{}"), "--settings") == "{}"

    launched = AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment="")
    assert launched._uncontained_autonomy()

    live = AgentSession(Bridge(), "t", containment="")
    with pytest.raises(UncontainedAutonomy, match="no containment"):
        live.set_policy(Policy.AUTONOMOUS)
    assert live.policy is Policy.STRICT

    # Narrowing and the rung that asks for no sandbox are untouched by the edge.
    live.set_policy(Policy.PERMISSIVE)
    assert cast(Policy, live.policy) is Policy.PERMISSIVE
    assert AgentSession(Bridge(), "t", containment="")._uncontained_autonomy() is None


@pytest.mark.parametrize("blank", [" ", "\n", "\t \r\n", "\u00a0"])
def test_a_containment_string_of_only_whitespace_is_no_containment(blank: str) -> None:
    """
    The other edge of the type, and the one the transport does not cover. A blank
    string is truthy, so the SDK does put `--settings` on argv with it -- read off
    the transport here, since that is the whole reason the guard cannot borrow the
    transport's test -- and a flag whose value names no settings is not a sandbox.
    Both paths refuse it as they refuse `""`.
    """
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    launched = AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment=blank)
    transport = SubprocessCLITransport(prompt="t", options=launched._options())
    transport._cli_path = "claude"
    command = transport._build_command()
    assert flag_value(command, "--settings") == blank

    assert launched._unpaired(Policy.AUTONOMOUS) is True
    assert launched._uncontained_autonomy()

    live = AgentSession(Bridge(), "t", containment=blank)
    with pytest.raises(UncontainedAutonomy, match="no containment"):
        live.set_policy(Policy.AUTONOMOUS)
    assert live.policy is Policy.STRICT

    # The rungs that ask for no sandbox are not refused over it.
    live.set_policy(Policy.PERMISSIVE)
    assert cast(Policy, live.policy) is Policy.PERMISSIVE
    assert AgentSession(Bridge(), "t", containment=blank)._uncontained_autonomy() is None


def test_a_running_contained_session_narrowed_from_the_top_rung_is_not_widened_back_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The admission this used to pin is withdrawn (planning/2026-11-25, B5). The
    sandbox is still on the process, so the containment guard would let the top
    rung back on; the prompts were written for the rung the process started
    under, so a widening is a restart and never a live move. The narrowing that
    precedes it is live, since it is the brake.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        session.revoke_policy()
        assert session.policy is Policy.STRICT
        with pytest.raises(WidenedWhileRunning, match="is a restart"):
            session.set_policy(Policy.AUTONOMOUS)
        assert session.policy is Policy.STRICT
        assert session._uncontained_autonomy() is None

    _run_turns(monkeypatch, scenario, Policy.AUTONOMOUS, SANDBOX)


def test_containment_has_no_setter_under_its_public_name() -> None:
    """
    The guard judges what the process is started with, and that holds only while
    the two are one value. `--settings` is argv: a session whose options went out
    with none has no sandbox whatever its attribute is later made to say, and a
    guard answered by the later value would admit the top rung onto it.

    What is established is the public name and no more. The field behind it is an
    ordinary attribute, which Python will assign for anyone who spells the
    underscore; the two tests below say what stands in for a lock on it.
    """
    session = AgentSession(Bridge(), "t")
    assert session._options().settings is None

    with pytest.raises(AttributeError):
        session.containment = "{}"  # type: ignore[misc]

    assert session.containment is None
    with pytest.raises(UncontainedAutonomy):
        session.set_policy(Policy.AUTONOMOUS)
    assert session.policy is Policy.STRICT


def test_the_field_behind_containment_is_assignable_and_the_guard_would_believe_it() -> None:
    """
    Pins the limit, not a protection. An assignment to `_containment` after
    construction is admitted by the language and answers the guard, so the top
    rung is then granted to a session whose process may have started with no
    sandbox. Nothing at runtime stops it; what stops it is that nothing in the
    application does it, which
    `test_nothing_in_the_application_assigns_the_field_behind_containment` holds
    the tree to.
    """
    session = AgentSession(Bridge(), "t")

    session._containment = SANDBOX

    assert session.containment == SANDBOX
    session.set_policy(Policy.AUTONOMOUS)
    assert session.policy is Policy.AUTONOMOUS


def test_nothing_in_the_application_assigns_the_field_behind_containment() -> None:
    """
    The one write is in `AgentSession.__init__`. Read off the syntax tree of every
    module in the package and every script, so a second write -- an assignment, an
    augmented one, a `setattr` or a `__dict__` update naming the field -- fails
    here instead of quietly making the guard answerable by a value the process
    never received.
    """
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    writes: list[str] = []
    named: list[str] = []
    for source in sorted([*(root / "pptmstr").rglob("*.py"), *(root / "scripts").rglob("*.py")]):
        tree = ast.parse(source.read_text(), filename=str(source))
        owner: dict[ast.AST, str] = {}
        for outer in ast.walk(tree):
            if isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for inner in ast.walk(outer):
                    owner.setdefault(inner, outer.name)
        for node in ast.walk(tree):
            where = f"{source.relative_to(root)}:{getattr(node, 'lineno', 0)}"
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "_containment"
                and isinstance(node.ctx, (ast.Store, ast.Del))
            ):
                writes.append(f"{where} in {owner.get(node, '<module>')}")
            if isinstance(node, ast.Constant) and node.value == "_containment":
                named.append(where)

    assert writes == [next(w for w in writes if w.endswith(" in __init__"))], writes
    assert writes[0].startswith("pptmstr/driver.py:")
    # No `setattr(session, "_containment", ...)` and no `__dict__["_containment"]`.
    assert named == []


def test_the_guard_reads_the_value_the_options_carry() -> None:
    """
    The other half of the same claim: the string the guard counts as contained is
    the one that reaches `ClaudeAgentOptions.settings`, not a second field that
    happens to agree with it.
    """
    session = AgentSession(Bridge(), "t", containment=SANDBOX)

    assert session._options().settings is session.containment
    assert session._unpaired(Policy.AUTONOMOUS) is False


def test_a_rung_that_starts_requiring_containment_is_refused_on_both_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Asking the rung and naming it give the same answers on the ladder as it
    stands, because exactly one rung says yes. So the ladder is changed under the
    guard: `PERMISSIVE` is made the rung that requires containment and
    `AUTONOMOUS` one that does not. A guard that names `AUTONOMOUS` gets every
    line here backwards.
    """
    monkeypatch.setattr(
        "pptmstr.driver.requires_containment", lambda policy: policy is Policy.PERMISSIVE
    )

    live = AgentSession(Bridge(), "t")
    with pytest.raises(UncontainedAutonomy):
        live.set_policy(Policy.PERMISSIVE)
    assert live.policy is Policy.STRICT
    live.set_policy(Policy.AUTONOMOUS)
    assert cast(Policy, live.policy) is Policy.AUTONOMOUS

    assert AgentSession(Bridge(), "t", policy=Policy.PERMISSIVE)._uncontained_autonomy()
    assert AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS)._uncontained_autonomy() is None


def test_an_uncontained_session_built_at_the_top_rung_narrows_to_the_one_below() -> None:
    """
    `revoke_policy` covers the move to `STRICT`; this is the other narrowing, to
    the rung that asks for no sandbox, from the one arrangement `run` refuses.
    """
    session = AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS)

    session.set_policy(Policy.PERMISSIVE)

    assert session.policy is Policy.PERMISSIVE
    assert session._uncontained_autonomy() is None


# -- what the gate's write region does and does not exclude -------------------


@pytest.mark.parametrize(
    "rel",
    [".git/hooks/pre-commit", ".git/config", ".mcp.json"],
)
def test_the_gate_refuses_a_write_to_a_path_under_cwd_that_the_sandbox_protects(
    tmp_path: Path, rel: str
) -> None:
    """
    These three, with ``.claude/**``, are the paths `planning/2026-09-03` §8 lists
    as the sandbox's protected ones, and the CLI protects each from a write tool
    too. Under the top rung the gate refuses them ahead of its region, as it does
    every path the CLI protects (tests/test_protected_paths.py), so they are not
    in the region a write tool reaches.
    """
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)

    spec = _gate(_autonomous(tmp_path), "Write", {"file_path": str(target), "content": "x"})

    assert spec["permissionDecision"] == "deny"
    assert "protected path: " in spec["permissionDecisionReason"]


# -- a cancel delivered while the sub-agent drain is cleaning up -------------------


def test_a_cancel_that_lands_while_the_subagent_drain_is_cleaning_up_is_not_absorbed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The drain cancels its own pending read on the way out and waits for it to die.
    A cancellation of the session arriving during that wait is the pool's one cancel
    and must come out the other side -- after the read has finished dying, not
    instead of it.
    """
    monkeypatch.setattr("pptmstr.driver.SUBAGENT_POLL_S", 0.01)
    session = AgentSession(Bridge(), task="lead", interactive=False)

    async def scenario() -> tuple[bool, bool]:
        dying = asyncio.Event()
        dead = asyncio.Event()

        class Client:
            def receive_messages(self) -> AsyncIterator[None]:
                async def stream() -> AsyncIterator[None]:
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        dying.set()
                        await asyncio.sleep(0.05)  # the read takes a moment to die
                        dead.set()
                        raise
                    yield None

                return stream()

        session._live_subagents.add("a")
        session._subagent_seen_at["a"] = time.monotonic()
        drain = asyncio.ensure_future(
            session._await_subagents(
                _as_client(Client()), Translator(session.node_id, session.transcript)
            )
        )
        await asyncio.sleep(0.03)  # the read is parked, a few quiet ticks pass
        session._live_subagents.clear()  # what SubagentStop does
        await dying.wait()  # the drain is now waiting on the read in its finally
        drain.cancel()  # what SessionPool._retire does
        try:
            await drain
        except asyncio.CancelledError:
            return True, dead.is_set()
        return False, dead.is_set()

    assert asyncio.run(scenario()) == (True, True)


def test_a_read_that_fails_while_it_is_abandoned_fails_nobody(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    What the abandoned read ends up holding is discarded, an exception included: it
    is neither the session's failure nor something left for asyncio to report as
    never retrieved when the task is collected.
    """
    import gc

    monkeypatch.setattr("pptmstr.driver.SUBAGENT_POLL_S", 0.01)
    session = AgentSession(Bridge(), task="lead", interactive=False)
    reported: list[str] = []

    async def scenario() -> None:
        asyncio.get_running_loop().set_exception_handler(
            lambda loop, context: reported.append(str(context.get("message")))
        )

        class Client:
            def receive_messages(self) -> AsyncIterator[None]:
                async def stream() -> AsyncIterator[None]:
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        raise RuntimeError("the transport went first") from None
                    yield None

                return stream()

        session._live_subagents.add("a")
        session._subagent_seen_at["a"] = time.monotonic()
        drain = asyncio.ensure_future(
            session._await_subagents(
                _as_client(Client()), Translator(session.node_id, session.transcript)
            )
        )
        await asyncio.sleep(0.03)
        session._live_subagents.clear()
        await asyncio.wait_for(drain, timeout=2.0)
        del drain
        gc.collect()
        await asyncio.sleep(0)
        gc.collect()

    asyncio.run(scenario())
    assert reported == []


def test_a_message_sent_before_the_session_has_a_client_is_dropped_without_a_trace() -> None:
    """
    A measurement of what is lost, not a property worth having: no intent and no
    transcript line, only the log. A relaunch held behind an ending run is in this
    state for the length of that run's teardown.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="t", interactive=False)
    before = session.transcript.text()
    asyncio.run(session.send("are you there"))
    assert bridge.drain() == []
    assert session.transcript.text() == before


def test_the_gate_stamps_an_amendment_and_says_when_the_operator_edited_it() -> None:
    """
    ``amend_task`` reads two things only the gate can know: who is amending, which
    the reducer's whole rule is asked of, and whether the operator rewrote the
    call, which decides if the amender's basis is kept. A tool on the server and
    missing from the stamp list gets neither -- ``_stamp_bus_call`` answers None
    for it. The input carries a forged edit stamp and a forged sender, since a
    stamp that is only added proves nothing about one that is already there.
    """
    from pptmstr.bridge import Bridge
    from pptmstr.bus import EDITED_KEY, FROM_KEY, qualified
    from pptmstr.driver import AgentSession

    session = AgentSession(Bridge(), "task")
    forged = {"task_id": "t1", "detail": "x", EDITED_KEY: True, FROM_KEY: ["s9", None]}
    node = ("s1", "agent-7")

    plain = session._stamp_bus_call(qualified("amend_task"), forged, node)
    edited = session._stamp_bus_call(qualified("amend_task"), forged, node, edited=True)

    assert plain is not None and edited is not None
    assert (list(plain[FROM_KEY]), plain[EDITED_KEY]) == (["s1", "agent-7"], False)
    assert edited[EDITED_KEY] is True


# -- addresses from an earlier run of the session ------------------------------------


def _resumed_with(addresses: dict[str, str | None]):  # type: ignore[no-untyped-def]
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.templates import FEATURE

    return AgentSession(
        Bridge(), task="t", template=FEATURE, resume="s-old", restored_addresses=addresses
    )


def _start(session, *agents: tuple[str, str]) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    async def all_of_them() -> None:
        for agent_id, agent_type in agents:
            await session._subagent_start(_start_hook_input(agent_id, agent_type), None, CTX)

    asyncio.run(all_of_them())


def test_a_new_agent_is_never_given_an_address_the_restored_board_names() -> None:
    """
    The board the session resumed holds a claim by ``builder-2``. This process
    has started no builder, and its first two would be ``builder`` and
    ``builder-2`` again -- the second reading the old claim as its own.
    """
    session = _resumed_with({"builder": "old-1", "builder-2": "old-2"})

    _start(session, ("new-1", "builder"), ("new-2", "builder"))

    assert session.role_of((session.session_id, "new-1")) == "builder-3"
    assert session.role_of((session.session_id, "new-2")) == "builder-4"
    # Nothing is running under the old names, so nothing is routed to them.
    assert session.resolve_role("builder-2") is None
    assert session.known_roles() == ("lead", "builder-3", "builder-4")


def test_an_agent_that_starts_under_its_original_id_gets_its_address_back() -> None:
    """
    If the CLI wakes an earlier agent under the id it had, it is that agent: the
    claims the board holds under ``builder-2`` are its own, wherever in the
    spawn order it comes back.
    """
    session = _resumed_with({"builder": "old-1", "builder-2": "old-2"})

    _start(session, ("old-2", "builder"), ("new-1", "builder"))

    assert session.resolve_role("builder-2") == (session.session_id, "old-2")
    assert session.role_of((session.session_id, "new-1")) == "builder-3"


def test_an_agent_that_comes_back_under_a_new_id_is_a_new_agent() -> None:
    """
    The other answer to the unmeasured question. Nothing is guessed from the
    role: an id the table does not hold never inherits an address.
    """
    session = _resumed_with({"builder": "old-1"})

    _start(session, ("not-old-1", "builder"))

    assert session.role_of((session.session_id, "not-old-1")) == "builder-2"
    assert session.resolve_role("builder") is None


def test_an_address_the_log_knows_with_no_id_is_reserved_and_handed_to_nobody() -> None:
    session = _resumed_with({"reviewer": None})

    _start(session, ("r-1", "reviewer"))

    assert session.role_of((session.session_id, "r-1")) == "reviewer-2"


def test_a_restored_address_is_matched_as_the_driver_writes_them() -> None:
    session = _resumed_with({" Builder ": "old-1"})

    _start(session, ("new-1", "builder"))

    assert session.role_of((session.session_id, "new-1")) == "builder-2"


def test_a_session_given_no_table_allocates_as_it_always_did() -> None:
    session = _resumed_with({})

    _start(session, ("a-1", "builder"), ("a-2", "builder"))

    assert session.known_roles() == ("lead", "builder", "builder-2")


def test_an_address_from_before_the_resume_is_not_reported_as_a_spelling_mistake() -> None:
    """
    A third mistake beside timing and counting: the name is right and the agent
    is from the earlier run. "has not been started yet" would have the lead
    start a builder and expect it to be the one holding the claim.
    """
    session = _resumed_with({"builder": "old-1"})

    said = session.role_status("builder")

    assert "before it was resumed" in said and "not been started" not in said
    _start(session, ("old-1", "builder"))
    assert session.resolve_role("builder") == (session.session_id, "old-1")


def test_a_sender_from_the_earlier_run_is_named_as_the_board_names_it() -> None:
    """
    ``read_inbox`` renders a sender with ``role_of``. Mail an earlier agent
    posted is from ``builder, from an earlier run`` -- the board's words for it
    -- and not from nobody in particular; replying to that name is answered
    with why, not as a misspelling.
    """
    from pptmstr.model import BEFORE_RESTART, restored_party

    session = _resumed_with({"builder": "old-1", "reviewer": None})
    sid = session.session_id

    assert session.role_of((sid, "old-1")) == f"builder, {BEFORE_RESTART}"
    assert session.resolve_role(f"builder, {BEFORE_RESTART}") is None
    assert "before it was resumed" in session.role_status(f"Builder, {BEFORE_RESTART}")
    # No id, no name: the stand-in the store made for it is not an agent's id.
    assert session.role_of(restored_party(sid, "reviewer")) is None
    assert session.role_of((sid, "never-heard-of")) is None
    assert session.role_of(("another-session", "old-1")) is None

    _start(session, ("old-1", "builder"))
    assert session.role_of((sid, "old-1")) == "builder"


def test_the_table_a_relaunch_is_given_is_everything_this_run_decided_from() -> None:
    session = _resumed_with({"builder": "old-1", "reviewer": None})

    _start(session, ("new-1", "builder"), ("old-1", "builder"))

    assert session.addresses() == {"builder": "old-1", "builder-2": "new-1", "reviewer": None}
    again = _resumed_with(session.addresses())
    _start(again, ("new-2", "builder"), ("new-1", "builder"))
    assert again.addresses() == {**session.addresses(), "builder-3": "new-2"}


# -- the end of a run settles every sub-agent that has not stopped ----------------


@pytest.mark.parametrize(
    ("asked", "ends_as"),
    [(True, AgentState.CANCELLED), (False, AgentState.FAILED)],
    ids=["a teardown somebody asked for", "any other end"],
)
def test_the_end_of_a_run_ends_the_live_the_given_up_and_not_the_stopped(
    asked: bool, ends_as: AgentState
) -> None:
    """
    Four sub-agents when the run ends: one working, one this session gave up on
    for its silence, one given up on and since woken, one that stopped. A
    given-up agent's record is FAILED, which a later word from it turns back
    into running in the store while this session no longer counts it -- so it is
    ended again, for the reason it was given up on. The woken one is live again
    and ends for the run's reason, and a stopped one is left as it stopped.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)
    sid = session.session_id

    async def scene() -> Sequence[object]:
        for agent_id in ("working", "quiet", "woken", "stopped"):
            await _fire_start(session, agent_id)
        for agent_id in ("quiet", "woken"):
            session._settle_subagent(agent_id, "no sign of life for 600s", time.monotonic())
        await _fire_start(session, "woken")
        await _fire_stop(session, "stopped", "done")
        bridge.drain()
        session.teardown_requested = asked
        session._settle_subagents_at_run_end("its session died")
        return bridge.drain()

    ends = asyncio.run(scene())

    assert all(isinstance(end, AgentFinished) for end in ends)
    assert {end.node_id: end.state for end in ends} == {  # type: ignore[attr-defined]
        (sid, "working"): ends_as,
        (sid, "quiet"): ends_as,
        (sid, "woken"): ends_as,
    }
    reasons = {end.node_id[1]: end.error for end in ends}  # type: ignore[attr-defined]
    assert reasons == (
        dict.fromkeys(("working", "quiet", "woken"))
        if asked
        else {
            "working": "its session died",
            "quiet": "no sign of life for 600s",
            "woken": "its session died",
        }
    )
    assert session._outstanding_subagents() == 0
    assert session._given_up == {} and session._subagent_seen_at == {}


_STOPPED = dict(task_id="sub-1", task_type="local_agent", message="Successfully stopped task: x")


@pytest.mark.parametrize(
    ("response", "caller", "stopped"),
    [
        (_STOPPED, None, True),
        ({**_STOPPED, "message": "Task sub-1 had already ended"}, None, False),
        ({**_STOPPED, "task_id": "sub-2"}, None, False),
        ({**_STOPPED, "task_type": "local_bash"}, None, False),
        (_STOPPED, "sub-2", False),
    ],
    ids=["stopped", "already-ended", "not-held", "not-an-agent", "called-by-a-subagent"],
)
def test_the_leads_taskstop_cancels_the_subagent_and_withdraws_what_it_asked(
    response: dict[str, Any], caller: str | None, stopped: bool
) -> None:
    bridge = Bridge()
    bridge.start()
    session = AgentSession(bridge, task="lead", interactive=False)
    node, store = (session.session_id, "sub-1"), Store()
    cmd = Command("cmd-20261013T000000Z-000000000001", node, "make", "r", "e", 1.0)
    hook = {"tool_name": "TaskStop", "tool_response": response, "agent_id": caller}

    def pump() -> None:
        for effect in store.apply_all(bridge.drain()):
            bridge.settle(effect)

    try:
        store.apply(spawn(session.node_id))
        for agent in ("sub-1", "sub-2"):
            bridge.submit(_fire_start(session, agent)).result(5)
        bridge.submit(_fire_stop(session, "sub-2", "ok")).result(5)  # on its own
        pump()
        store.apply(CommandRequested(node, cmd, None, 1.0))
        store.apply(DecisionRaised(node, _raised(asker=node)))
        call = bridge.submit(session._post_tool_use(hook, "tu-1", None))  # type: ignore[arg-type]
        while not call.done() or not bridge.to_ui.empty():
            pump()  # answers the board read the hook waits on
            time.sleep(0.002)
    finally:
        bridge.stop()

    held = store.snapshot()
    assert (held.nodes[node].state is AgentState.CANCELLED) is stopped
    assert held.nodes[(session.session_id, "sub-2")].state is AgentState.DONE
    assert any(c.state is CommandState.ASKED for c in held.commands.values()) is not stopped
    assert [d.is_open for d in held.decisions.values()] == [not stopped]
    if stopped:
        why = "its agent was stopped by the lead"
        (command,), (decision,) = held.commands.values(), held.decisions.values()
        assert command.end is not None and command.end.outcome == Withdrawn(why)
        assert getattr(decision.outcome, "reason", None) == why
        assert why in row_state(command, 0.0).text and why in outcome_label(decision, 9e9)


def test_a_given_up_subagent_that_stops_or_starts_again_is_not_ended_with_the_run() -> None:
    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)

    async def scene() -> Sequence[object]:
        for agent_id in ("stops-late", "woken"):
            await _fire_start(session, agent_id)
            session._settle_subagent(agent_id, "quiet", time.monotonic())
        await _fire_stop(session, "stops-late", "an answer after all")
        await _fire_start(session, "woken")
        await _fire_stop(session, "woken", "woken and done")
        bridge.drain()
        session._settle_subagents_at_run_end("its session died")
        return bridge.drain()

    assert asyncio.run(scene()) == []


# -- one line of the CLI's output that is over the transport's limit ---------------


class _ExitedProcess:
    returncode = 0

    async def wait(self) -> int:
        return 0

    def terminate(self) -> None:
        return None

    def kill(self) -> None:
        return None


def _fed_client(frames: list[dict[str, Any]], on_prompt: Any = None) -> Any:
    """
    A real ``ClaudeSDKClient`` over the SDK's own subprocess transport, with the
    subprocess replaced by a script: the handshake is answered, and the first
    prompt is answered with ``frames``, written as the CLI writes them -- one JSON
    line each, in the 64 KiB chunks a pipe read returns -- and then end of
    stream. Everything that frames, bounds and parses a line is the SDK's.
    """
    import anyio
    from claude_agent_sdk import ClaudeSDKClient
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    class _Scripted(SubprocessCLITransport):
        def __init__(self, options: Any) -> None:
            super().__init__(prompt="", options=options)
            self._to_stdout, self._from_cli = anyio.create_memory_object_stream[str](4096)

        async def connect(self) -> None:
            self._process = _ExitedProcess()  # type: ignore[assignment]
            self._stdout_stream = self._from_cli  # type: ignore[assignment]
            self._ready = True

        async def write(self, data: str) -> None:
            sent = json.loads(data)
            if sent.get("type") == "control_request":
                known = sent["request"]["subtype"] == "initialize"
                reply = {"request_id": sent["request_id"]} | (
                    {"subtype": "success", "response": {}}
                    if known
                    else {"subtype": "error", "error": "not scripted"}
                )
                line = json.dumps({"type": "control_response", "response": reply})
                await self._to_stdout.send(line + "\n")
            elif sent.get("type") == "user":
                if on_prompt is not None:
                    await on_prompt()
                for frame in frames:
                    line = json.dumps(frame) + "\n"
                    for at in range(0, len(line), 65536):
                        await self._to_stdout.send(line[at : at + 65536])
                await self._to_stdout.aclose()

        async def end_input(self) -> None:
            return None

        async def close(self) -> None:
            # A pipe is closed by its process exiting; this stream has no process.
            await self._to_stdout.aclose()
            await self._from_cli.aclose()
            await super().close()

    return lambda options: ClaudeSDKClient(options=options, transport=_Scripted(options))


# The line that ended the operator's session twice: a Read of six PDF pages, each
# page a base64 JPEG inside the one tool result.
_SIX_PDF_PAGES = 1_287_886


def _tool_result_frame(session_id: str, size: int) -> dict[str, Any]:
    """
    A ``user`` frame carrying one tool result, ``size`` characters long as a line.
    """
    image = {"type": "base64", "media_type": "image/jpeg", "data": ""}
    frame: dict[str, Any] = {
        "type": "user",
        "session_id": session_id,
        "parent_tool_use_id": None,
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_read",
                    "content": [
                        {"type": "text", "text": "PDF pages extracted"},
                        {"type": "image", "source": image},
                    ],
                }
            ],
        },
    }
    image["data"] = "A" * (size - len(json.dumps(frame)))
    assert len(json.dumps(frame)) == size
    return frame


def _run_fed(
    monkeypatch: pytest.MonkeyPatch,
    session: AgentSession,
    frames: list[dict[str, Any]],
    subagents: tuple[str, ...],
) -> Snapshot:
    async def working_subagents() -> None:
        for agent_id in subagents:
            await _fire_start(session, agent_id)

    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", _fed_client(frames, working_subagents))
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    store = Store()
    asyncio.run(session.run())
    store.apply_all(session.bridge.drain())
    return store.snapshot()


def _turn(session_id: str, size: int) -> list[dict[str, Any]]:
    return [
        {"type": "system", "subtype": "init", "session_id": session_id},
        _tool_result_frame(session_id, size),
        {
            "type": "result",
            "subtype": "success",
            "duration_ms": 1,
            "duration_api_ms": 1,
            "is_error": False,
            "num_turns": 1,
            "session_id": session_id,
        },
    ]


@pytest.mark.parametrize(
    "size",
    [_SIX_PDF_PAGES, 16 * 1024 * 1024],
    ids=["six PDF pages, as seen", "several times the twenty a Read allows"],
)
def test_a_tool_result_far_over_the_sdks_default_limit_is_delivered(
    monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    """
    The session reads on past the frame: the turn's result, which is the line
    after it, is what moves the root to waiting for the operator.
    """
    session = AgentSession(Bridge(), task="read the datasheet", interactive=False)
    seen: list[int] = []
    handle = Translator.handle

    def measuring(self: Translator, message: object) -> list[Any]:
        if isinstance(message, UserMessage) and isinstance(message.content, list):
            seen.extend(
                len(part["source"]["data"])
                for block in message.content
                if isinstance(block, ToolResultBlock) and isinstance(block.content, list)
                for part in block.content
                if part.get("type") == "image"
            )
        return handle(self, message)

    monkeypatch.setattr(Translator, "handle", measuring)
    # The operator's close ends the stream, so a failure could only be the read's.
    session.teardown_requested = True

    snap = _run_fed(monkeypatch, session, _turn(session.session_id, size), ())

    assert len(seen) == 1 and seen[0] > size - 1024, "the whole result reached the driver"
    root = snap.nodes[session.node_id]
    assert (root.state, root.error) == (AgentState.DONE, None)
    assert snap.needs_you == ()
    assert "CLIJSONDecodeError" not in session.transcript.text()


def test_the_stream_limit_is_what_the_cli_is_launched_with_and_clears_the_api_request_cap() -> None:
    """
    A tool result has to fit one Messages request to reach the model, and that is
    32 MB. A limit under it is a limit a usable result can exceed.
    """
    from pptmstr.driver import MAX_STREAM_FRAME

    session = AgentSession(Bridge(), task="t", interactive=False)

    assert session._options().max_buffer_size == MAX_STREAM_FRAME
    assert MAX_STREAM_FRAME >= 2 * 32 * 1024 * 1024


def test_a_line_over_the_limit_is_one_failure_row_that_says_what_was_too_big(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The session dies, as it must: the transport raises and nothing skips a frame.
    What the operator is owed is one row, the root's, leading with what was too
    large and what to do, with the SDK's own error kept after it -- and not a row
    for each sub-agent that was working when it happened.
    """
    monkeypatch.setattr("pptmstr.driver.MAX_STREAM_FRAME", 1024 * 1024)
    session = AgentSession(Bridge(), task="lead", interactive=False)
    sid = session.session_id

    snap = _run_fed(
        monkeypatch, session, _turn(sid, _SIX_PDF_PAGES), subagents=("reviewer", "builder")
    )

    (owed,) = snap.needs_you
    assert isinstance(owed, SessionFailed) and owed.node == session.node_id
    assert owed.summary.startswith(
        "one message from this session's CLI was larger than pptmstr's 1 MB stream limit"
    )
    told, raw = (owed.error or "").split("\n")
    assert "PDF pages or images" in told and "reads fewer" in told
    assert raw.startswith("CLIJSONDecodeError: ") and "1048576" in raw
    assert told in session.transcript.text()

    from pptmstr.model import ENDED_WITH_SESSION_TOPIC

    assert snap.nodes[session.node_id].state is AgentState.FAILED
    for agent_id in ("reviewer", "builder"):
        worker = snap.nodes[(sid, agent_id)]
        assert (worker.state, worker.topic) == (AgentState.CANCELLED, ENDED_WITH_SESSION_TOPIC)
        assert worker.error == f"its session died: {owed.error}"
    assert not snap.any_active


def test_a_line_that_is_not_json_is_not_reported_as_one_that_was_too_long() -> None:
    """
    The transport raises one type for both, and only the cause tells them apart.
    """
    from claude_agent_sdk import CLIJSONDecodeError
    from claude_agent_sdk._internal.transport.subprocess_cli import _parse_stdout_line

    from pptmstr.driver import death_reason, frame_over_limit

    with pytest.raises(CLIJSONDecodeError) as corrupt:
        _parse_stdout_line('{"type": "user", "mess')

    assert not frame_over_limit(corrupt.value)
    assert death_reason(corrupt.value) == f"CLIJSONDecodeError: {corrupt.value}"
    assert death_reason(RuntimeError("boom")) == "RuntimeError: boom"


def test_a_subagent_given_up_on_before_its_session_failed_keeps_its_own_failure() -> None:
    """
    ``session_failed`` speaks for the sub-agents that were working until the
    session died, and for no other: one that had already gone quiet stopped for a
    reason of its own, which the root's row does not carry.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="lead", interactive=False)
    sid = session.session_id

    async def scene() -> Sequence[object]:
        for agent_id in ("working", "quiet"):
            await _fire_start(session, agent_id)
        session._settle_subagent("quiet", "no sign of life for 600s", time.monotonic())
        bridge.drain()
        session._settle_subagents_at_run_end("its session died", session_failed=True)
        return bridge.drain()

    ends = [end for end in asyncio.run(scene()) if isinstance(end, AgentFinished)]

    assert {end.node_id: (end.state, end.error) for end in ends} == {
        (sid, "working"): (AgentState.CANCELLED, "its session died"),
        (sid, "quiet"): (AgentState.FAILED, "no sign of life for 600s"),
    }
    assert session._outstanding_subagents() == 0 and session._given_up == {}


# -- the opening text of a run: the task, or a resume's message ------------------------


class _HearingClient(_FakeClient):
    """
    A fake client that keeps what it was sent.
    """

    def __init__(self, messages: list[object], heard: list[object], **kwargs: object) -> None:
        super().__init__(messages, **kwargs)  # type: ignore[arg-type]
        self._heard = heard

    async def query(self, prompt: object, session_id: str = "default") -> None:
        self._heard.append(prompt)


def _run_hearing(
    session: AgentSession, messages: list[object], monkeypatch: pytest.MonkeyPatch
) -> list[object]:
    heard: list[object] = []
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient", lambda **_: _HearingClient(messages, heard)
    )
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    asyncio.run(session.run())
    return heard


def _announced(bridge: Bridge) -> list[AgentSpawned]:
    return [i for i in bridge.drain() if isinstance(i, AgentSpawned) and i.node_id[1] is None]


def test_a_fresh_session_is_sent_its_task_and_announced_under_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bridge = Bridge()
    session = AgentSession(bridge, task="build the parser")

    heard = _run_hearing(session, [result(terminal_reason="completed")], monkeypatch)

    assert heard == ["build the parser"]
    assert {spawn.task for spawn in _announced(bridge)} == {"build the parser"}


def test_a_resume_is_sent_its_message_once_and_keeps_the_title_it_had(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The hazard is a resume that re-sends the session its first task, or one that
    renames the session after the message. The session is built as the resume
    form's spec builds it: the session's own task, and the typed text beside it.
    What the client hears is the text and only the text; what the store is told,
    by the pool's announce, is the task, and the run does not announce it again.
    """
    bridge = Bridge()
    session = AgentSession(
        bridge, task="build the parser", resume="sess-old", message="ok, carry on with step 3"
    )
    session.announce()

    heard = _run_hearing(session, [_init("sess-old"), result(session_id="sess-old")], monkeypatch)

    assert heard == ["ok, carry on with step 3"]
    (announced,) = _announced(bridge)
    assert announced.task == "build the parser"
    said = "".join(
        session.transcript.read(seg.start, seg.end) for seg in session.transcript.segments()
    )
    assert "> ok, carry on with step 3" in said and "build the parser" not in said


def test_an_empty_message_is_still_the_message_and_not_the_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    ``None`` is "no message"; a message that happens to be empty is not the task.
    """
    session = AgentSession(Bridge(), task="build the parser", message="")

    assert _run_hearing(session, [result()], monkeypatch) == [""]


def test_a_run_says_it_started_once_and_only_after_the_opening_text_was_handed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AgentSession(Bridge(), task="build the parser")
    heard: list[object] = []
    seen: list[list[object]] = []
    session.on_started = lambda: seen.append(list(heard))
    monkeypatch.setattr(
        "pptmstr.driver.ClaudeSDKClient",
        lambda **_: _HearingClient([result(), result()], heard),
    )

    asyncio.run(session.run())

    assert seen == [["build the parser"]]


def test_a_run_refused_before_it_connects_never_says_it_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    What the session's file is written from. A session built at the rung that
    needs containment, with none, is refused by ``run`` ahead of the client: it
    was announced, it sent nothing, and it must not report a start.
    """
    bridge = Bridge()
    session = AgentSession(bridge, task="t", policy=Policy.AUTONOMOUS)
    started: list[bool] = []
    session.on_started = lambda: started.append(True)

    heard = _run_hearing(session, [result()], monkeypatch)

    assert heard == [] and started == []
    ends = [i for i in bridge.drain() if isinstance(i, AgentFinished)]
    assert [end.state for end in ends] == [AgentState.FAILED]


def test_a_start_callback_that_raises_does_not_end_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge = Bridge()
    session = AgentSession(bridge, task="build the parser")

    def told() -> None:
        raise OSError("the disk is full")

    session.on_started = told
    # The operator's close ends the stream, so a failure could only be the callback's.
    session.teardown_requested = True
    store = Store()
    heard = _run_hearing(session, [result(terminal_reason="completed")], monkeypatch)
    store.apply_all(bridge.drain())

    assert heard == ["build the parser"]
    assert store.snapshot().nodes[session.node_id].state is AgentState.DONE


def test_send_says_whether_a_client_took_the_text() -> None:
    """
    ``DROPPED`` is a text that was dropped: nothing was connected. The caller
    records "the last message this session was sent" in ``on_handed``, which a
    dropped one never calls.
    """
    session = AgentSession(Bridge(), task="t")
    handed: list[str] = []

    async def both() -> tuple[Sent, Sent]:
        before = await session.send("too early", lambda: handed.append("too early"))
        session._client = _FakeClient([])  # type: ignore[assignment]
        return before, await session.send("now", lambda: handed.append("now"))

    assert asyncio.run(both()) == (Sent.DROPPED, Sent.HANDED)
    assert handed == ["now"]


class _RefusesItsText(_FakeClient):
    """A client that connects and whose ``query`` raises: the pipe was closed."""

    async def query(self, prompt: object, session_id: str = "default") -> None:
        raise BrokenPipeError("the CLI closed its stdin")


def test_a_run_whose_opening_send_raised_is_never_said_to_have_reached_the_cli(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    A root leaving SPAWNING is what the shell reads as "a run reached the CLI",
    and it is what lets the session's file be created (``fleetsync.changes``).
    Said before the text was handed over, a ``query`` that raised leaves a file
    holding an end and nothing of a launch -- an untitled card at the next start
    for a session that was never given anything.
    """
    from pptmstr import fleetsync

    bridge = Bridge()
    session = AgentSession(bridge, task="build the parser")
    started: list[bool] = []
    session.on_started = lambda: started.append(True)
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: _RefusesItsText([]))
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)

    asyncio.run(session.run())

    intents = bridge.drain()
    assert not [i for i in intents if isinstance(i, StateChanged) and i.node_id == session.node_id]
    (end,) = [i for i in intents if isinstance(i, AgentFinished)]
    assert end.state is AgentState.FAILED and "stdin" in (end.error or "")
    assert started == []

    # And what the shell derives from those steps creates no file.
    store = Store()
    derived: list[fleetsync.Change] = []
    for intent in intents:
        before = store.snapshot()
        store.apply(intent, now=1.0)
        derived += fleetsync.changes(before, intent, store.snapshot(), 100.0)
    assert derived and not [change for change in derived if change.started]


def test_a_message_is_said_to_be_read_only_once_the_client_has_taken_it() -> None:
    """The order inside ``send``, for a message sent mid-conversation as well."""
    bridge = Bridge()
    session = AgentSession(bridge, task="t")
    seen: list[int] = []

    class Client:
        async def query(self, prompt: object, session_id: str = "default") -> None:
            seen.append(len([i for i in bridge.drain() if isinstance(i, StateChanged)]))

    session._client = Client()  # type: ignore[assignment]
    assert asyncio.run(session.send("and then the tests")) is Sent.HANDED
    assert seen == [0], "nothing was said while the text was still ours"
    (said,) = [i for i in bridge.drain() if isinstance(i, StateChanged)]
    assert said.state is AgentState.THINKING


def test_a_session_resumed_under_a_label_says_so_when_it_announces() -> None:
    """
    The store builds the root's record from the announce and from nothing else,
    so a title that is only the CLI's label has to be said there or the record
    passes it off as the task: Fork and Retry start new sessions from that field.
    """
    bridge = Bridge()
    session = AgentSession(
        bridge, task="A summary of it", resume="sess-old", message="ok", task_is_label=True
    )
    session.announce()
    plain = AgentSession(bridge, task="build the parser")
    plain.announce()

    store = Store()
    store.apply_all(bridge.drain())
    snap = store.snapshot()
    labelled = snap.nodes[session.node_id]
    assert (labelled.task, labelled.task_is_label, labelled.titled_by_label) == (
        "A summary of it",
        True,
        True,
    )
    assert not snap.nodes[plain.node_id].titled_by_label


# -- the command tools follow the session's containment, and not its rung ---------------


def _served_tools(session: AgentSession) -> set[str]:
    """The tool names the session's own bus server announces to its CLI."""
    from pptmstr.bus import SERVER_NAME
    from tests.mcp_wire import list_tools

    server = session._mcp_servers()[SERVER_NAME]["instance"]
    return set(asyncio.run(list_tools(server)))


_COMMAND_NAMES = {"request_command", "read_commands", "withdraw_command"}


@pytest.mark.parametrize(
    "containment", [None, "", " ", "\n\t", "{}", " {} ", "x", '{"disableAllHooks": true}', SANDBOX]
)
def test_contained_is_the_guards_own_reading_of_the_settings_string(
    containment: str | None,
) -> None:
    """
    One predicate. ``_unpaired`` refuses a rung by it and the bus offers the
    command tools by it, so a string the guard calls absent can never be a
    session that is offered a way to run a command outside a sandbox it does
    not have.
    """
    session = AgentSession(Bridge(), "t", containment=containment)
    needing = [rung for rung in Policy if requires_containment(rung)]

    assert needing
    for rung in needing:
        assert session.contained is not session._unpaired(rung)
    assert session.contained is is_contained(containment)


@pytest.mark.parametrize("policy", list(Policy))
@pytest.mark.parametrize("containment", [None, "", " ", "{}", SANDBOX])
def test_a_session_has_the_command_tools_exactly_when_its_process_is_contained(
    policy: Policy, containment: str | None
) -> None:
    """
    Against a real session's own server, at every rung it can be constructed on.
    Keyed on the containment and not on the gate: a contained session at STRICT
    has the three, and no rung gives them to a session with no sandbox.
    """
    contained = is_contained(containment)
    if requires_containment(policy) and not contained:
        # The arrangement the driver refuses to start; it is still constructible,
        # and its server must not have the tools either.
        assert AgentSession(Bridge(), "t", policy=policy, containment=containment)._unpaired(policy)
    session = AgentSession(Bridge(), "t", policy=policy, containment=containment)

    assert bool(_COMMAND_NAMES & _served_tools(session)) is contained
    assert (_COMMAND_NAMES <= _served_tools(session)) is contained


def test_narrowing_a_contained_session_does_not_take_the_command_tools_away() -> None:
    """The sandbox is still on the process after the rung moves, so the tools are still its."""
    from pptmstr.bus import qualified

    session = AgentSession(Bridge(), "t", policy=Policy.AUTONOMOUS, containment=SANDBOX)
    session.set_policy(Policy.STRICT)

    assert session.contained and _COMMAND_NAMES <= _served_tools(session)
    assert session._stamp_bus_call(qualified("request_command"), {}, ("s1", None)) is not None


def test_the_gate_stamps_a_command_tool_for_a_contained_session_and_for_no_other() -> None:
    """
    The stamp list is the session's own server's list. A contained session's
    request carries the sender the gate authenticated over one the model wrote;
    an uncontained session has no such tool, and a call naming it is left alone
    to be answered by the CLI as a tool that does not exist.
    """
    from pptmstr.bus import EDITED_KEY, FROM_KEY, qualified

    forged = {"command": "make install", FROM_KEY: ["s9", None], EDITED_KEY: True}
    node = ("s1", "agent-7")
    for name in sorted(_COMMAND_NAMES):
        stamped = AgentSession(Bridge(), "t", containment=SANDBOX)._stamp_bus_call(
            qualified(name), forged, node
        )
        assert stamped is not None
        assert (list(stamped[FROM_KEY]), stamped[EDITED_KEY]) == (["s1", "agent-7"], False)
        for absent in (None, "", " "):
            session = AgentSession(Bridge(), "t", containment=absent)
            assert session._stamp_bus_call(qualified(name), forged, node) is None
    # The tools every session has are stamped for both.
    for containment in (None, SANDBOX):
        session = AgentSession(Bridge(), "t", containment=containment)
        assert session._stamp_bus_call(qualified("read_board"), {}, node) is not None


@pytest.mark.parametrize("containment", [None, SANDBOX])
def test_the_prompts_and_the_tool_lists_are_built_from_the_sessions_containment(
    containment: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The briefing names the command tools only where the server has them, so both
    prompt builders and every restricted role's tool list are handed the one
    fact the server was built from -- and a role told about the tool has it.
    """
    from pptmstr.templates import COMMAND_TOOL_NAMES

    seen = _briefing_spy(monkeypatch)
    template = WorkTemplate(
        name="t",
        description="d",
        lead_prompt="p",
        roles=(
            Role(name="builder", description="d", prompt="p"),
            Role(name="reviewer", description="d", prompt="p", tools=("Read",)),
        ),
    )
    session = AgentSession(Bridge(), task="lead", template=template, containment=containment)

    prompt = session._system_prompt()
    team = session._team()

    assert seen["contained"] == [session.contained] * 3
    assert prompt is not None and team is not None
    assert ("request_command" in str(prompt)) is session.contained
    assert team["builder"].tools is None
    restricted = team["reviewer"].tools
    assert restricted is not None
    assert (set(COMMAND_TOOL_NAMES) <= set(restricted)) is session.contained
    assert bool(set(COMMAND_TOOL_NAMES) & set(restricted)) is session.contained
    for definition in team.values():
        assert ("request_command" in definition.prompt) is session.contained


# -- run_granted follows the grants the session was started with -------------------------


def _armed() -> tuple[Any, ...]:
    """Two grants as ``grant.resolve`` makes them, with the program already resolved."""
    from pptmstr import grant

    made = []
    for line in ("gh pr view {number} --repo acme/api", "gh pr diff {number} --repo acme/api"):
        template = grant.parse(line)
        assert isinstance(template, grant.Template), template
        made.append(grant.Grant(template=template, program="/usr/bin/gh"))
    return tuple(made)


def _granted_template() -> WorkTemplate:
    return WorkTemplate(
        name="t",
        description="d",
        lead_prompt="p",
        roles=(
            Role(name="builder", description="d", prompt="p"),
            Role(name="reviewer", description="d", prompt="p", tools=("Read",)),
        ),
    )


@pytest.mark.parametrize("containment", [None, SANDBOX])
def test_a_session_started_with_no_grants_has_no_run_granted_anywhere(
    containment: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The default, and the must-not-break: no grants handed in means no tool on the
    server, no stamp for a call naming it, and no briefing or role list that names
    it -- contained or not.
    """
    from pptmstr.bus import qualified
    from pptmstr.templates import GRANTED_HEADING, GRANTED_TOOL_NAME

    seen = _briefing_spy(monkeypatch)
    session = AgentSession(
        Bridge(), task="lead", template=_granted_template(), containment=containment
    )

    assert session.grants == ()
    assert "run_granted" not in _served_tools(session)
    assert session._stamp_bus_call(qualified("run_granted"), {}, ("s1", None)) is None
    prompt, team = session._system_prompt(), session._team()
    assert prompt is not None and team is not None
    assert seen["grants"] == [()] * 3
    assert "run_granted" not in str(prompt) and GRANTED_HEADING not in str(prompt)
    for definition in team.values():
        assert "run_granted" not in definition.prompt
        assert GRANTED_TOOL_NAME not in (definition.tools or ())


def test_a_session_started_with_grants_has_run_granted_on_every_side() -> None:
    """
    A contained session handed grants offers the tool, stamps a call to it, and
    names it in the lead's briefing, in each worker's prompt and in a restricted
    role's tool list. One of the four missing is a tool offered that the gate
    leaves unstamped, or one named that the server does not have.
    """
    from pptmstr.bus import EDITED_KEY, FROM_KEY, qualified
    from pptmstr.templates import GRANTED_HEADING, GRANTED_TOOL_NAME

    armed = _armed()
    session = AgentSession(
        Bridge(), task="lead", template=_granted_template(), containment=SANDBOX, grants=armed
    )

    assert session.grants == armed
    assert "run_granted" in _served_tools(session)
    forged = {"grant": 1, FROM_KEY: ["s9", None], EDITED_KEY: True}
    stamped = session._stamp_bus_call(qualified("run_granted"), forged, ("s1", "agent-7"))
    assert stamped is not None
    assert (list(stamped[FROM_KEY]), stamped[EDITED_KEY]) == (["s1", "agent-7"], False)
    prompt, team = session._system_prompt(), session._team()
    assert prompt is not None and team is not None
    assert GRANTED_HEADING in str(prompt)
    for definition in team.values():
        assert GRANTED_HEADING in definition.prompt
    restricted = team["reviewer"].tools
    assert restricted is not None and GRANTED_TOOL_NAME in restricted


def test_grants_handed_to_an_uncontained_session_give_it_no_run_granted() -> None:
    """
    Every reader of ``grants`` also requires containment, so a launch that hands
    grants to a session with no sandbox still has no way to run them.
    """
    from pptmstr.bus import qualified
    from pptmstr.templates import GRANTED_HEADING, GRANTED_TOOL_NAME

    session = AgentSession(Bridge(), task="lead", template=_granted_template(), grants=_armed())

    assert "run_granted" not in _served_tools(session)
    assert session._stamp_bus_call(qualified("run_granted"), {}, ("s1", None)) is None
    assert GRANTED_HEADING not in str(session._system_prompt())
    team = session._team()
    assert team is not None
    assert GRANTED_TOOL_NAME not in (team["reviewer"].tools or ())


def test_a_stamped_run_granted_call_reaches_the_handler_and_runs_under_the_grant() -> None:
    """
    End to end through the session's own server: the call the gate stamped is
    the call the handler accepts, and the store records it as the stamped
    sender's run under the grant the session was handed. Unstamped, the bus
    refuses it (``bus.UnstampedCall``), which is what a stamp set that left
    ``run_granted`` out would do to every call.
    """
    from pptmstr.bus import SERVER_NAME, qualified
    from pptmstr.command import Granted
    from pptmstr.intents import GrantsArmed
    from tests.mcp_wire import call_tool

    armed = _armed()
    bridge = Bridge()
    bridge.start()
    try:
        session = AgentSession(bridge, task="lead", containment=SANDBOX, grants=armed)
        session.announce()
        store = Store()
        store.apply_all(bridge.drain())
        store.apply(GrantsArmed(session_id=session.session_id, grants=armed, at=time.time()))
        server = session._mcp_servers()[SERVER_NAME]["instance"]
        args = {"grant": 2, "values": {"number": "15109"}}
        stamped = session._stamp_bus_call(qualified("run_granted"), args, session.node_id)
        assert stamped is not None

        unstamped = bridge.submit(call_tool(server, "run_granted", dict(args))).result(5.0)
        pending = bridge.submit(call_tool(server, "run_granted", dict(stamped)))
        deadline = time.monotonic() + 5.0
        while not pending.done():
            for effect in store.apply_all(bridge.drain(), now=time.monotonic()):
                bridge.settle(effect)
            assert time.monotonic() < deadline, "run_granted was never answered"
            time.sleep(0.002)
        answer = pending.result(timeout=5.0)
    finally:
        bridge.stop()

    assert unstamped.is_error
    assert not answer.is_error, answer.content
    (made,) = store.snapshot().commands.values()
    assert answer.text.startswith(f"Command {made.id} was started under grant 2")
    assert made.asker == session.node_id and made.run is not None
    assert isinstance(made.run.approval, Granted) and made.run.approval.grant == armed[1]


# -- tool entries --------------------------------------------------------------

# Each case: a call and its result as the SDK delivers them, and the two lines the
# transcript held for them before tool calls became entries -- literals, computed
# once from the formatting code the lines have always come from, so a change to the
# derivation shows up here as a byte difference rather than agreeing with itself.
_TOOL_LINE_CASES: dict[str, tuple[str, dict[str, Any], object, bool, str, str]] = {
    "bash": (
        "Bash",
        {
            "command": "cd /home/me/project && .venv/bin/python -m pytest -q "
            "tests/test_transcript.py -k entries",
            "description": "Run the transcript tests",
            "timeout": 120000,
        },
        "".join(f"PASSED tests/test_transcript.py::test_{i}\n" for i in range(12)),
        False,
        "\nBash(command=cd /home/me/project && .venv/bin/python -m pytest -q test..., "
        "description=Run the transcript tests, timeout=120000)\n",
        "Bash -> PASSED tests/test_transcript.py::test_0\nPASSED tests/test_transcript.py"
        "::test_1\nPASSED tests/test_transcript.py::test_2\nPASSED tests/test_transcript.py"
        "::test_3\nPASSED tests/test_transcript.py::test_4\nPASSED tests/test_transcript.py"
        "::test_5\nPASSED tests/test_transcript.py::test_6\nPASSED tests/test...\n",
    ),
    "edit": (
        "Edit",
        {
            "file_path": "/home/me/project/pptmstr/transcript.py",
            "old_string": "def a():\n    return 1\n" * 4,
            "new_string": "def a():\n    return 2\n",
            "replace_all": False,
        },
        "The file has been updated.",
        False,
        "\nEdit(file_path=/home/me/project/pptmstr/transcript.py, old_string=def a():\n"
        "    return 1\ndef a():\n    return 1\ndef a():\n    ..., new_string=def a():\n"
        "    return 2\n,...)\n",
        "Edit -> The file has been updated.\n",
    ),
    "read": (
        "Read",
        {"file_path": "/a/b.py", "offset": 10, "limit": 50},
        "".join(f"{i:>6}\tline {i}\n" for i in range(40)),
        False,
        "\nRead(file_path=/a/b.py, offset=10, limit=50)\n",
        "Read ->      0\tline 0\n     1\tline 1\n     2\tline 2\n     3\tline 3\n"
        "     4\tline 4\n     5\tline 5\n     6\tline 6\n     7\tline 7\n     8\tline 8\n"
        "     9\tline 9\n    10\tline 10\n    11\tline 11\n    12\tline 12\n"
        "    13\tline 13\n    14\tline 14\n    15\tline 15\n    16\tline 16\n"
        "    17\tline 17\n    18\tline 18\n    19\tline 19\n    20\t...\n",
    ),
    "webfetch": (
        "WebFetch",
        {"url": "https://example.com/docs/a/very/long/path/that/goes/on/and/on", "prompt": "Sum"},
        [{"type": "text", "text": "A page."}],
        False,
        "\nWebFetch(url=https://example.com/docs/a/very/long/path/that/goes/on/an..., "
        "prompt=Sum)\n",
        "WebFetch -> [{'type': 'text', 'text': 'A page.'}]\n",
    ),
    "error": (
        "Bash",
        {"command": "false"},
        "Exit code 1",
        True,
        "\nBash(command=false)\n",
        "Bash -> Exit code 1\n",
    ),
    "undrawable": (
        "Bash",
        {"command": "printf 'a\x00b\udc80'"},
        "a\x00b\udc80 \\u0000 done",
        False,
        "\nBash(command=printf 'a\\u0000b\\udc80')\n",
        "Bash -> a\\u0000b\\udc80 \\u005cu0000 done\n",
    ),
}


@pytest.mark.parametrize("case", sorted(_TOOL_LINE_CASES))
def test_a_tool_call_and_result_draw_the_lines_they_always_drew(case: str) -> None:
    """
    The lines are derived from the entry now, and every pane draws them: a byte of
    difference here is a byte of difference on screen.
    """
    name, args, content, is_error, call_line, result_line = _TOOL_LINE_CASES[case]
    tr, transcript = make()
    tr.handle(AssistantMessage(content=[ToolUseBlock(id="t1", name=name, input=args)], model="m"))
    tr.handle(
        UserMessage(
            content=[ToolResultBlock(tool_use_id="t1", content=content, is_error=is_error)]  # type: ignore[arg-type]
        )
    )
    assert transcript.text() == call_line + result_line
    kinds = [s.kind for s in transcript.segments()]
    assert kinds == [
        SegmentKind.TOOL_CALL,
        SegmentKind.ERROR if is_error else SegmentKind.TOOL_RESULT,
    ]
    assert transcript.segments()[0].meta == (("tool", name), ("tool_use_id", "t1"))
    assert transcript.segments()[1].meta == ()


@pytest.mark.parametrize("case", sorted(_TOOL_LINE_CASES))
def test_a_tool_entry_holds_what_the_line_was_cut_from(case: str) -> None:
    """
    Every argument whole, the output whole, as the SDK delivered them -- a NUL and a
    lone surrogate included, since an output viewer copies what the tool returned.
    """
    name, args, content, is_error, _, _ = _TOOL_LINE_CASES[case]
    tr, transcript = make()
    tr.handle(AssistantMessage(content=[ToolUseBlock(id="t1", name=name, input=args)], model="m"))
    tr.handle(
        UserMessage(
            content=[ToolResultBlock(tool_use_id="t1", content=content, is_error=is_error)]  # type: ignore[arg-type]
        )
    )
    entry = transcript.tool_entry("t1")
    assert entry is not None and entry.result is not None
    assert entry.name == name
    assert dict(entry.input or {}) == args
    assert entry.result.output == (content if isinstance(content, str) else repr(content))
    assert entry.result.is_error is is_error
    assert entry.result.dropped_bytes == 0
    call, result_seg = transcript.segments()
    assert transcript.tool_entries(call.start, call.end) == (entry,)
    assert transcript.tool_entries(result_seg.start, result_seg.end) == (entry,)


def test_a_result_for_a_call_never_seen_is_kept_under_the_name_the_line_gives() -> None:
    tr, transcript = make()
    tr.handle(UserMessage(content=[ToolResultBlock(tool_use_id="gone", content="ok")]))
    assert transcript.text() == "tool -> ok\n"
    entry = transcript.tool_entry("gone")
    assert entry is not None and entry.result is not None
    assert (entry.name, entry.input, entry.call, entry.result.output) == ("tool", None, None, "ok")


def test_a_result_whose_is_error_is_unset_is_a_result_not_an_error() -> None:
    tr, transcript = make()
    tr.handle(AssistantMessage(content=[ToolUseBlock(id="t1", name="Read", input={})], model="m"))
    tr.handle(UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="x", is_error=None)]))
    entry = transcript.tool_entry("t1")
    assert entry is not None and entry.result is not None and entry.result.is_error is False
    assert transcript.segments()[-1].kind is SegmentKind.TOOL_RESULT


# -- the CLI's git-status prompt section, switched off ------------------------------
#
# The CLI builds that section by running ``git status`` in its working directory, in
# its own unsandboxed process, before the first turn
# (notes/2026-10-15-the-cli-runs-git-in-its-cwd.md). ``driver.GIT_STATUS_OFF`` is the
# switch. These hold that every shape of launch carries it, that it is the only thing
# it changes, and that a value the operator's environment exports the other way does
# not reach the CLI.

_GIT_SWITCH = "CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS"
_GIT_RESUMED = "11111111-1111-4111-8111-111111111111"

# The options fields each launch set to something other than the SDK's default before
# the switch existed, read off ``_options()`` on the tree the switch was added to. The
# switch adds ``env`` to each and nothing else.
_FIELDS_BEFORE_SWITCH = {
    "hooks",
    "include_partial_messages",
    "max_buffer_size",
    "mcp_servers",
    "model",
    "permission_mode",
    "stderr",
    "strict_mcp_config",
    "thinking",
}


def _git_launches() -> dict[str, tuple[dict[str, Any], set[str]]]:
    """
    A fork is a fresh launch of a recorded spec (``app._fork`` -> ``_launch``), so it
    is the new-session shape with a cwd; it is listed so the claim covers it by name.
    """
    from pptmstr.figures import fences
    from pptmstr.gate.sandbox import containment_settings

    # Every launch appends what the reply pane draws, where anything draws, and
    # passes the plugin pptmstr ships (tests/test_skill_ship.py).
    before = _FIELDS_BEFORE_SWITCH | {"plugins"}
    before |= {"system_prompt"} if fences.session_prompt() else set()
    return {
        "new": ({}, before | {"session_id"}),
        "fork": ({"cwd": "/srv/tree"}, before | {"session_id", "cwd"}),
        "resume": ({"resume": _GIT_RESUMED}, before | {"resume", "system_prompt"}),
        "contained": ({"containment": containment_settings()}, before | {"session_id", "settings"}),
        "contained resume": (
            {"containment": containment_settings(), "resume": _GIT_RESUMED},
            before | {"resume", "system_prompt", "settings"},
        ),
    }


_GIT_LAUNCH_NAMES = ["new", "fork", "resume", "contained", "contained resume"]


@pytest.mark.parametrize("launch", _GIT_LAUNCH_NAMES)
def test_every_launch_carries_the_git_status_switch(launch: str) -> None:
    kwargs, _ = _git_launches()[launch]
    assert AgentSession(Bridge(), task="t", **kwargs)._options().env == {_GIT_SWITCH: "1"}


@pytest.mark.parametrize("launch", _GIT_LAUNCH_NAMES)
def test_the_git_status_switch_is_the_only_field_it_adds(launch: str) -> None:
    import dataclasses

    from claude_agent_sdk import ClaudeAgentOptions

    kwargs, before = _git_launches()[launch]
    options = AgentSession(Bridge(), task="t", **kwargs)._options()
    default = ClaudeAgentOptions()

    changed = {
        f.name
        for f in dataclasses.fields(options)
        if getattr(options, f.name) != getattr(default, f.name)
    }
    assert changed == before | {"env"}


@pytest.mark.parametrize("launch", _GIT_LAUNCH_NAMES)
def test_the_git_status_switch_leaves_the_argv_as_it_was(launch: str) -> None:
    """
    The environment is the switch's whole channel. An uncontained launch in particular
    still has no ``--settings``: the other switch would have given it one.
    """
    import dataclasses

    from claude_agent_sdk import ClaudeAgentOptions
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    kwargs, _ = _git_launches()[launch]
    options = AgentSession(Bridge(), task="t", **kwargs)._options()

    def argv(opts: ClaudeAgentOptions) -> list[str]:
        transport = SubprocessCLITransport("", opts)
        transport._cli_path = "claude"
        return transport._build_command()

    assert argv(options) == argv(dataclasses.replace(options, env={}))
    if "containment" not in kwargs:
        assert not has_flag(argv(options), "--settings")


def test_the_git_status_switch_the_options_carry_is_a_copy() -> None:
    from pptmstr.driver import GIT_STATUS_OFF

    AgentSession(Bridge(), task="t")._options().env[_GIT_SWITCH] = "0"
    assert GIT_STATUS_OFF == {_GIT_SWITCH: "1"}
    assert AgentSession(Bridge(), task="t")._options().env == {_GIT_SWITCH: "1"}


@pytest.mark.parametrize("exported", ["0", "", "false"])
def test_the_operators_environment_cannot_switch_git_status_back_on(
    exported: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Through the transport's real merge rather than by reading it: ``connect`` builds
    the spawn environment from ``os.environ`` and ``options.env``, and the CLI reads
    the variable before ``includeGitInstructions``, so what lands here is what decides.
    The spawn is replaced by a capture that starts nothing.
    """
    import dataclasses

    import anyio
    from claude_agent_sdk import CLIConnectionError
    from claude_agent_sdk._internal.transport import subprocess_cli

    monkeypatch.setenv(_GIT_SWITCH, exported)
    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    seen: dict[str, str] = {}

    class _Spawned(Exception):
        pass

    async def capture(*_args: Any, env: dict[str, str], **_kwargs: Any) -> Any:
        seen.update(env)
        raise _Spawned

    # The transport calls ``anyio.open_process`` through the module, so this is it.
    monkeypatch.setattr(anyio, "open_process", capture)
    options = dataclasses.replace(
        AgentSession(Bridge(), task="t")._options(), cli_path="/nonexistent/claude"
    )

    # The transport wraps whatever the spawn raised; the cause is checked so that a
    # failure before the spawn cannot pass for one at it.
    with pytest.raises(CLIConnectionError) as raised:
        asyncio.run(subprocess_cli.SubprocessCLITransport("", options).connect())
    assert isinstance(raised.value.__cause__, _Spawned)

    assert seen[_GIT_SWITCH] == "1"


class _RefusesOnce:
    """A client whose first ``query`` raises and whose later ones are taken."""

    def __init__(self) -> None:
        self.taken: list[object] = []

    async def query(self, prompt: object, session_id: str = "default") -> None:
        if not self.taken:
            self.taken.append(None)
            raise BrokenPipeError("the CLI closed its stdin")
        self.taken.append(prompt)


@pytest.mark.parametrize("behind", [False, True], ids=["idle", "behind-a-turn"])
def test_a_send_that_raised_opens_no_turn_and_the_next_prompt_owns_the_answer(
    behind: bool,
) -> None:
    """
    A prompt line opens a turn (or joins the one going on), and only the
    result of a prompt the CLI took ends one. A send whose ``query`` raised must
    leave the turns as they were, or every later prompt reads the turn before its
    own. Its line stays in the log, where the operator wrote it, with the
    failure said under it.
    """
    session = AgentSession(Bridge(), task="t")
    client = _RefusesOnce()
    session._client = client  # type: ignore[assignment]
    t = session.transcript
    if behind:
        t.append(SegmentKind.SYSTEM, "\n> earlier\n")
        t.append(SegmentKind.OUTPUT, "working")
    turns = (list(t._turn_starts), list(t._turn_ends), list(t._joined))

    with pytest.raises(BrokenPipeError):
        asyncio.run(session.send("lost"))
    assert (list(t._turn_starts), list(t._turn_ends), list(t._joined)) == turns
    assert "> lost" in t.text() and "not sent" in t.text()

    if behind:
        t.end_turn()
    assert asyncio.run(session.send("kept")) is Sent.HANDED
    t.append(SegmentKind.OUTPUT, "the answer")
    t.end_turn()
    assert t.turn_prose() == "the answer"
    assert t.turn() == (t.text().index("the answer"), False)


# -- effort (planning/2026-11-20-effort-is-chosen-per-session-and-role.md, R1) ----------


def _with_cli(options: Any) -> Any:
    """``options`` with a CLI path, which the transport needs to lay out its argv."""
    import dataclasses

    return dataclasses.replace(options, cli_path="/usr/bin/claude")


def test_a_session_with_no_effort_builds_the_argv_it_always_did() -> None:
    """The property eff-1 may not break: None puts no ``--effort`` on argv."""
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    plain = AgentSession(Bridge(), task="t", cwd="/w")
    argv = SubprocessCLITransport("", _with_cli(plain._options()))._build_command()

    assert plain._options().effort is None
    assert not has_flag(argv, "--effort")


@pytest.mark.parametrize("level", ["low", "medium", "high", "xhigh", "max"])
def test_a_session_asks_the_cli_for_the_effort_it_was_launched_with(level: str) -> None:
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    asked = AgentSession(Bridge(), task="t", cwd="/w", effort=level)  # type: ignore[arg-type]
    argv = SubprocessCLITransport("", _with_cli(asked._options()))._build_command()

    assert flag_values(argv, "--effort") == [level]
    plain = SubprocessCLITransport(
        "", _with_cli(AgentSession(Bridge(), task="t", cwd="/w")._options())
    )

    # The same argv but for the effort, the session's own minted id aside.
    def same(args: list[str]) -> list[str]:
        return without_flag(args, "--session-id")

    assert same(without_flag(argv, "--effort")) == same(plain._build_command())


def test_the_announce_carries_the_effort_and_the_record_keeps_it_for_a_relaunch() -> None:
    from pptmstr.model import LaunchSpec

    bridge = Bridge()
    session = AgentSession(bridge, task="t", cwd="/w", effort="xhigh")
    session.announce()
    (spawned,) = [i for i in bridge.drain() if isinstance(i, AgentSpawned)]
    assert spawned.effort == "xhigh"

    store = Store()
    store.apply(spawned)
    record = store.snapshot().nodes[session.node_id]
    assert record.effort == "xhigh"
    assert LaunchSpec.from_record(record).effort == "xhigh"


# -- sb-2: a gate moved while the session runs is told to it -----------------------------


class _Queries:
    """A connected client that keeps what it was handed."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    async def query(self, prompt: str, session_id: str = "default") -> None:
        self.queries.append(prompt)


def _moved_while_running(*moves: Policy) -> tuple[AgentSession, _Queries]:
    """A connected session told STRICT, its gate moved through ``moves`` at once."""
    session = AgentSession(Bridge(), task="t", cwd="/w")
    client = _Queries()

    async def scenario() -> None:
        session._loop = asyncio.get_running_loop()
        session._policy_told = Policy.STRICT
        session._client = client  # type: ignore[assignment]
        for move in moves:
            session.set_policy(move)
        for _ in range(3):
            await asyncio.sleep(0)

    asyncio.run(scenario())
    return session, client


def test_a_gate_moved_while_the_session_runs_is_told_to_it_once() -> None:
    from pptmstr.waketext import PPTMSTR_SAYS

    session, client = _moved_while_running(Policy.PERMISSIVE)

    (notice,) = client.queries
    assert notice.startswith(PPTMSTR_SAYS + "\n")
    assert "moved this session's gate while it runs" in notice
    assert "gate `strict`, not contained until now; gate `permissive`, not contained" in notice
    assert "A `Bash` command that only reads runs without approval" in notice
    assert session._policy_told is Policy.PERMISSIVE
    (line,) = [s for s in session.transcript.segments() if s.kind is SegmentKind.NOTICE]
    assert notice.strip() in session.transcript.read(line.start, line.end)


def test_moves_that_land_together_are_one_notice_of_where_the_gate_ends_up() -> None:
    _, client = _moved_while_running(Policy.PERMISSIVE, Policy.STRICT, Policy.PERMISSIVE)
    (notice,) = client.queries
    assert "gate `permissive`" in notice.split("from now on")[0]


def test_a_move_undone_before_it_is_told_tells_nothing() -> None:
    session, client = _moved_while_running(Policy.PERMISSIVE, Policy.STRICT)
    assert client.queries == [] and session._policy_told is Policy.STRICT


def test_a_move_before_the_session_runs_is_left_to_the_prompt() -> None:
    session = AgentSession(Bridge(), task="t", cwd="/w")
    session.set_policy(Policy.PERMISSIVE)
    assert session._loop is None and not session._tell_asked


def test_a_notice_leaves_the_sessions_displayed_state_alone() -> None:
    """sb-1's resume notice went out before the opening text and showed the card working."""
    bridge = Bridge()
    session = AgentSession(bridge, task="t", cwd="/w")
    client = _Queries()
    session._client = client  # type: ignore[assignment]

    assert asyncio.run(session.notify("This message is from pptmstr, not from the operator.\nx"))

    assert client.queries and bridge.drain() == []


def test_a_resume_into_another_write_region_is_told_and_the_same_one_is_not() -> None:
    from pptmstr.driver import LastRan, mode_change_notice

    moved = mode_change_notice(LastRan(Policy.STRICT, True, "/a"), Policy.STRICT, True, "/b")
    assert moved is not None and "different containment" in moved
    assert "contained to `/a` then; gate `strict`, contained to `/b` now" in moved
    assert "a write outside `/b` is denied" in moved
    assert mode_change_notice(LastRan(Policy.STRICT, True, "/a"), Policy.STRICT, True, "/a") is None
    # A run whose region nothing recorded is compared by the flag alone.
    assert mode_change_notice(LastRan(Policy.STRICT, True), Policy.STRICT, True, "/b") is None


def test_every_pptmstr_message_opens_with_the_same_sentence() -> None:
    from pptmstr.waketext import PPTMSTR_SAYS, WAKE_HEADING

    assert PPTMSTR_SAYS == "This message is from pptmstr, not from the operator."
    assert WAKE_HEADING == f"{PPTMSTR_SAYS} Waiting for you:"


# -- eff-3: a role's effort -----------------------------------------------------------


def _role_template(**fields: object) -> WorkTemplate:
    return WorkTemplate(
        name="t",
        description="d",
        lead_prompt="p",
        roles=(Role(name="builder", description="d", prompt="p", **fields),),  # type: ignore[arg-type]
    )


def test_a_role_with_no_effort_gives_the_definition_it_gave_before() -> None:
    """The property eff-3 may not break, and what reaches the wire: no effort key."""
    import dataclasses

    from claude_agent_sdk import AgentDefinition

    session = AgentSession(Bridge(), task="t", template=_role_template(), effort="max")
    team = session._team()
    assert team is not None
    (definition,) = team.values()

    assert definition.effort is None
    before = AgentDefinition(
        description=definition.description,
        prompt=definition.prompt,
        tools=definition.tools,
        model="inherit",
    )
    assert definition == before
    assert "effort" not in {k for k, v in dataclasses.asdict(definition).items() if v is not None}


def test_a_role_that_names_an_effort_is_sent_it() -> None:
    session = AgentSession(Bridge(), task="t", template=_role_template(effort="low"))
    team = session._team()
    assert team is not None and team["builder"].effort == "low"


@pytest.mark.parametrize(
    ("fields", "session_effort", "asked"),
    [
        ({}, None, None),
        ({}, "xhigh", "xhigh"),
        ({"effort": "low"}, "xhigh", "low"),
        ({"model": "claude-opus-5-5", "effort": "medium"}, "xhigh", "medium"),
    ],
    ids=["neither", "session-level", "role-level", "own-model"],
)
def test_a_sub_agents_record_says_the_effort_it_was_asked_to_run_at(
    fields: dict[str, object], session_effort: str | None, asked: str | None
) -> None:
    bridge = Bridge()
    session = AgentSession(
        bridge,
        task="t",
        template=_role_template(**fields),
        effort=session_effort,  # type: ignore[arg-type]
    )
    asyncio.run(session._subagent_start(_start_hook_input("a-1", "builder"), None, CTX))  # type: ignore[arg-type]
    asyncio.run(session._subagent_start(_start_hook_input("a-2", "Explore"), None, CTX))  # type: ignore[arg-type]

    builder, explorer = [i for i in bridge.drain() if isinstance(i, AgentSpawned)]
    assert builder.effort == asked
    assert explorer.effort is None, "a type outside the template was asked nothing by us"


# -- the effort a call ran at ---------------------------------------------------------


def _effort_emits(bridge: Bridge) -> list[Intent]:
    from pptmstr.intents import EffortApplied

    return [i for i in bridge.drain() if isinstance(i, EffortApplied)]


def test_a_calls_reported_effort_is_emitted_for_its_node_when_it_changes() -> None:
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.intents import EffortApplied

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")

    def call(level: str, agent_id: str | None = None) -> None:
        data = _gate_input("Read", {"file_path": "/tmp/x"}, agent_id)
        data["effort"] = {"level": level}
        asyncio.run(session._pre_tool_use(data, None, CTX))

    call("high")
    call("high")
    call("medium")
    call("max", "agent-qa")
    asyncio.run(
        _fire_post_with_effort(session, "agent-qa", {"level": "max"}),
    )
    asyncio.run(_fire_post_with_effort(session, "agent-qa", {"level": "low"}))

    assert _effort_emits(bridge) == [
        EffortApplied(session.node_id, "high"),
        EffortApplied(session.node_id, "medium"),
        EffortApplied((session.session_id, "agent-qa"), "max"),
        EffortApplied((session.session_id, "agent-qa"), "low"),
    ]


async def _fire_post_with_effort(session: AgentSession, agent_id: str, effort: object) -> None:
    data = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": "/tmp/x"},
        "tool_use_id": "tu-9",
        "agent_id": agent_id,
        "session_id": "sess-1",
        "cwd": "/tmp",
        "transcript_path": "/tmp/t.jsonl",
        "tool_response": {"type": "text"},
        "effort": effort,
    }
    await session._post_tool_use(cast(HookInput, data), "tu-9", CTX)


@pytest.mark.parametrize(
    "effort", [None, {}, {"level": ""}, {"level": 3}, "high", ["high"]], ids=repr
)
def test_a_hook_input_without_an_effort_level_records_nothing_and_decides_the_same(
    effort: Any,
) -> None:
    """
    The property: an input with no ``effort`` (an older CLI, a model without
    effort) or one of another shape emits nothing, and the gate's answer is the
    one it gives a call that reports a level.
    """
    import asyncio

    from pptmstr.bridge import Bridge
    from pptmstr.bus import qualified
    from pptmstr.driver import AgentSession

    bridge = Bridge()
    session = AgentSession(bridge, task="lead")
    for plain in (
        _gate_input("Read", {"file_path": "/tmp/x"}),
        _gate_input(qualified("claim_task"), {}, "agent-qa"),
    ):
        with_effort: PreToolUseHookInput = {**plain, "effort": {"level": "high"}}
        odd: PreToolUseHookInput = {**plain}
        if effort is not None:
            odd["effort"] = effort

        first = _without_call_time(asyncio.run(session._pre_tool_use(odd, None, CTX)))
        assert _effort_emits(bridge) == []
        second = _without_call_time(asyncio.run(session._pre_tool_use(with_effort, None, CTX)))
        assert first == second
        assert len(_effort_emits(bridge)) == 1


def _without_call_time(output: HookJSONOutput) -> dict[str, Any]:
    """A decision with the bus stamp's clock reading taken out, which differs per call."""
    out = cast(dict[str, Any], output)
    spec = dict(out.get("hookSpecificOutput", {}))
    if "updatedInput" in spec:
        spec["updatedInput"] = {k: v for k, v in spec["updatedInput"].items() if k != "_called_at"}
    return {**out, "hookSpecificOutput": spec}


# -- connector health (conn-3) --------------------------------------------------------


class _StatusClient:
    """As much of ``ClaudeSDKClient`` as a status read uses, counting the reads."""

    def __init__(self, answer: object = None, *, raises: Exception | None = None) -> None:
        self.answer = answer
        self.raises = raises
        self.reads = 0
        self.hold = False

    async def get_mcp_status(self) -> object:
        self.reads += 1
        if self.hold:
            await asyncio.Event().wait()
        if self.raises is not None:
            raise self.raises
        return self.answer


def _connected_session(*names: str) -> Any:
    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.settings import McpConnector

    connectors = tuple(McpConnector(name=n, url="https://x", id="mcpsrv_x") for n in names)
    return AgentSession(Bridge(), task="lead", connectors=connectors)


def _polled(bridge: Any) -> list[Any]:
    from pptmstr.intents import ConnectorCallEnded, ConnectorsPolled

    return [i for i in bridge.drain() if isinstance(i, ConnectorsPolled | ConnectorCallEnded)]


def test_readings_are_the_admitted_connectors_as_the_cli_reports_them() -> None:
    from pptmstr.driver import connector_readings
    from pptmstr.model import ConnectorReading

    servers = [
        {"name": "pptmstr", "status": "connected"},
        {"name": "slack", "status": "failed", "error": "upstream 503\nsecond line"},
        {"name": "jira", "status": "needs-auth"},
        {"name": 3},
        "not a server",
    ]
    assert connector_readings({"slack", "jira", "github"}, servers, 7.0) == (
        ConnectorReading("slack", "failed", "upstream 503 second line", 7.0),
        ConnectorReading("jira", "needs-auth", None, 7.0),
    )
    assert connector_readings({"slack"}, {"not": "a list"}, 7.0) == ()


def test_a_session_with_no_connector_starts_no_poll_and_sends_no_mcp_status() -> None:
    """The property's second half."""
    import asyncio as aio

    from pptmstr import driver

    session = _connected_session()
    client = _StatusClient({"mcpServers": []})
    session._client = client

    async def run() -> None:
        before = len(aio.all_tasks())
        async with session._connector_poll():
            assert len(aio.all_tasks()) == before
            await session._read_connectors()
            session._read_connectors_soon()
        assert driver.CONNECTOR_POLL_S == 60.0

    aio.run(run())
    assert client.reads == 0 and _polled(session.bridge) == []


def test_the_poll_reads_on_its_own_task_and_a_failed_read_is_said_as_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio as aio

    from pptmstr import driver
    from pptmstr.intents import ConnectorsPolled
    from pptmstr.model import ConnectorReading

    monkeypatch.setattr(driver, "CONNECTOR_POLL_S", 0.001)
    session = _connected_session("slack")
    good = _StatusClient({"mcpServers": [{"name": "slack", "status": "connected"}]})
    session._client = good

    async def run() -> None:
        async with session._connector_poll():
            while good.reads < 2:
                await aio.sleep(0.001)

    aio.run(run())
    first, *_ = _polled(session.bridge)
    assert isinstance(first, ConnectorsPolled) and first.failure is None
    assert first.readings == (ConnectorReading("slack", "connected", None, first.at),)

    session._client = _StatusClient(raises=RuntimeError("Control request timeout: mcp_status"))
    aio.run(session._read_connectors())
    (failed,) = _polled(session.bridge)
    assert failed.readings == () and failed.failure == (
        "RuntimeError: Control request timeout: mcp_status"
    )


def test_a_connector_call_outcome_is_recorded_and_its_error_read_is_not_awaited() -> None:
    """
    The property's first half: the message loop hands the read to a task of its
    own, so a status read that never answers holds nothing.
    """
    import asyncio as aio

    from claude_agent_sdk import ToolResultBlock, UserMessage

    from pptmstr.driver import Translator
    from pptmstr.intents import ConnectorCallEnded
    from pptmstr.model import ConnectorCall

    session = _connected_session("slack")
    stuck = _StatusClient({"mcpServers": []})
    stuck.hold = True
    session._client = stuck
    translator = Translator(session.node_id, session.transcript)
    translator._tool_names.update(
        {"tu-ok": "mcp__slack__post_message", "tu-bad": "mcp__slack__post_message", "tu-x": "Read"}
    )
    message = UserMessage(
        content=[
            ToolResultBlock(tool_use_id="tu-ok", content="posted", is_error=False),
            ToolResultBlock(
                tool_use_id="tu-bad",
                content=[{"type": "text", "text": "channel_not_found"}],
                is_error=True,
            ),
            ToolResultBlock(tool_use_id="tu-x", content="file", is_error=True),
        ]
    )

    async def run() -> None:
        async with session._connector_poll():
            session._connector_outcomes(message, translator)
            await aio.sleep(0.01)
            assert stuck.reads == 1 and len(session._connector_reads) == 1

    aio.run(run())
    ended = [i for i in _polled(session.bridge) if isinstance(i, ConnectorCallEnded)]
    assert [(e.call.name, e.call.ok, e.call.error) for e in ended] == [
        ("slack", True, None),
        ("slack", False, "channel_not_found"),
    ]
    assert isinstance(ended[0].call, ConnectorCall)


def test_a_call_the_gate_refused_is_never_a_connector_failure() -> None:
    """An operator's "no" arrives as an error result, and is not an outage."""
    from claude_agent_sdk import ToolResultBlock, UserMessage

    from pptmstr.driver import Translator

    session = _connected_session("slack")
    translator = Translator(session.node_id, session.transcript)
    translator._tool_names["tu-no"] = "mcp__slack__post_message"
    denied = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny"}}
    session._note_refused({"tool_use_id": "tu-no"}, denied)  # type: ignore[arg-type]

    session._connector_outcomes(
        UserMessage(
            content=[ToolResultBlock(tool_use_id="tu-no", content="rejected", is_error=True)]
        ),
        translator,
    )
    assert _polled(session.bridge) == []


def _refused(session: Any, call: str) -> None:
    denied = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny"}}
    session._note_refused({"tool_use_id": call}, denied)


def _results(*calls: tuple[str, bool]) -> Any:
    from claude_agent_sdk import ToolResultBlock, UserMessage

    return UserMessage(
        content=[
            ToolResultBlock(
                tool_use_id=call,
                content="PreToolUse:mcp__slack__post_message hook error: no" if bad else "ok",
                is_error=bad,
            )
            for call, bad in calls
        ]
    )


@pytest.mark.parametrize("names", [("slack",), ()])
def test_a_refused_calls_id_leaves_the_set_when_its_result_arrives(names: tuple[str, ...]) -> None:
    """
    conn-probe2 measured a hook-denied call getting one error result and no Post
    hook. That result is where its id leaves ``_gate_refused``, with connectors
    or without; it is still not a connector's outcome, and an id whose result has
    not come stays.
    """
    from pptmstr.driver import Translator

    session = _connected_session(*names)
    translator = Translator(session.node_id, session.transcript)
    translator._tool_names.update({"tu-no": "mcp__slack__post_message", "tu-later": "Read"})
    _refused(session, "tu-no")
    _refused(session, "tu-later")

    session._connector_outcomes(_results(("tu-no", True)), translator)

    assert session._gate_refused == {"tu-later"}
    assert _polled(session.bridge) == []


def test_a_refused_call_is_skipped_before_it_is_pruned() -> None:
    """
    The order that keeps the property: the id is checked against the set before
    it is discarded, so its own result is never read as the connector's, even in
    a message that also carries a real outcome.
    """
    from pptmstr.driver import Translator

    session = _connected_session("slack")
    translator = Translator(session.node_id, session.transcript)
    translator._tool_names.update(
        {"tu-no": "mcp__slack__post_message", "tu-yes": "mcp__slack__post_message"}
    )
    _refused(session, "tu-no")
    session._connector_outcomes(_results(("tu-no", True), ("tu-yes", False)), translator)
    ended = _polled(session.bridge)
    assert [(e.call.name, e.call.ok) for e in ended] == [("slack", True)]
    assert session._gate_refused == set()


def _calls_then_results(monkeypatch: pytest.MonkeyPatch, refused: str | None) -> Any:
    """
    Run a slack-connected session through ``run`` on a fed client: one assistant
    message calling ``tu-a`` and ``tu-b`` on slack, then each result twice, in two
    messages. ``refused`` is noted as the gate's refusal before the results come.
    The order ``run`` reads in (connector outcomes, then the translator) is the
    thing under test, so the messages go through ``run`` and not to the two
    halves by hand.
    """
    import asyncio as aio

    from claude_agent_sdk import AssistantMessage, ToolUseBlock

    from pptmstr.driver import AgentSession

    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = _connected_session("slack")
    assert isinstance(session, AgentSession)
    calls = AssistantMessage(
        content=[
            ToolUseBlock(id=call, name="mcp__slack__post_message", input={})
            for call in ("tu-a", "tu-b")
        ],
        model="m",
    )

    async def main() -> None:
        running = aio.ensure_future(session.run())
        await _quiet()
        await client.feed.put(calls)
        if refused is not None:
            _refused(session, refused)
        await _quiet()
        await client.feed.put(_results(("tu-a", refused == "tu-a"), ("tu-b", False)))
        await client.feed.put(_results(("tu-a", refused == "tu-a"), ("tu-b", False)))
        await _quiet()
        await client.feed.put(None)
        await running

    aio.run(main())
    return session


def test_an_allowed_calls_repeated_result_is_counted_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.intents import ConnectorCallEnded

    session = _calls_then_results(monkeypatch, refused=None)
    ended = [i for i in session.bridge.drain() if isinstance(i, ConnectorCallEnded)]
    assert [e.call.ok for e in ended] == [True, True], "tu-a and tu-b, once each"


def test_a_refused_calls_repeated_result_is_never_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The repeat is what conn-prune opened: the first result takes the id out of
    ``_gate_refused``, so only the tool name's leaving stops the second counting.
    """
    from pptmstr.intents import ConnectorCallEnded

    session = _calls_then_results(monkeypatch, refused="tu-a")
    ended = [i for i in session.bridge.drain() if isinstance(i, ConnectorCallEnded)]
    assert [e.call.ok for e in ended] == [True], "tu-b once, and tu-a never"
    assert session._gate_refused == set()


def test_a_root_connector_result_read_while_the_lead_waits_on_its_workers_is_counted_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    conn-drain: the lead's turn ends with a worker still running, so the next
    messages are read by ``_await_subagents`` and not by ``run``'s loop. A
    connector result there is counted, once, before the drain ends, and a
    refused call's is not, as in ``run``.

    Only the root's results are fed. Whether a sub-agent's connector results
    reach this stream at all is unmeasured (O4 in
    planning/2026-11-20-connectors-report-their-health.md); the drain counts
    whatever arrives, and this test does not claim either way.
    """
    import asyncio as aio
    import time

    from claude_agent_sdk import AssistantMessage, ToolUseBlock

    from pptmstr.intents import ConnectorCallEnded

    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = _connected_session("slack")
    counted: list[list[bool]] = []

    async def main() -> None:
        running = aio.ensure_future(session.run())
        await _quiet()
        await client.feed.put(
            AssistantMessage(
                content=[
                    ToolUseBlock(id=call, name="mcp__slack__post_message", input={})
                    for call in ("tu-a", "tu-b")
                ],
                model="m",
            )
        )
        await _quiet()
        _refused(session, "tu-a")
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0
        await client.feed.put(result())
        await _quiet()
        session.bridge.drain()

        await client.feed.put(_results(("tu-a", True), ("tu-b", False)))
        await client.feed.put(_results(("tu-a", True), ("tu-b", False)))
        await _quiet()
        assert session._live_subagents, "still in the drain"
        counted.append(
            [i.call.ok for i in session.bridge.drain() if isinstance(i, ConnectorCallEnded)]
        )

        session._live_subagents.clear()
        await client.feed.put(_working("done"))
        await _quiet()
        await client.feed.put(None)
        await running

    aio.run(main())
    assert counted == [[True]], "tu-b once, in the drain; tu-a never"
    assert session._gate_refused == set()


def _resumed_into_the_drain(monkeypatch: pytest.MonkeyPatch, in_drain: list[object]) -> Any:
    """
    Run a resumed, slack-connected session through ``run`` on a fed client: the
    lead's turn ends with a worker live, so ``in_drain`` is read by
    ``_await_subagents`` and not by ``run``'s loop. Returns the session once its
    run is over; whatever it emitted after the lead's turn is left on its bridge.
    """
    import asyncio as aio
    import time

    from pptmstr.bridge import Bridge
    from pptmstr.driver import AgentSession
    from pptmstr.settings import McpConnector

    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(
        Bridge(),
        task="carry on",
        resume=_RESUMED_ID,
        connectors=(McpConnector(name="slack", url="https://x", id="mcpsrv_x"),),
    )

    async def main() -> None:
        running = aio.ensure_future(session.run())
        await _quiet()
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0
        await client.feed.put(result(session_id=_RESUMED_ID))
        await _quiet()
        assert session._live_subagents, "in the drain"
        session.bridge.drain()
        for message in in_drain:
            await client.feed.put(message)
        await _quiet()
        session._live_subagents.clear()
        await client.feed.put(_working("done"))
        await _quiet()
        await client.feed.put(None)
        await running

    aio.run(main())
    return session


def test_an_init_frame_read_while_the_lead_waits_gets_every_step_runs_loop_gives_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    drain-shared: a held prompt released during the drain starts a turn, and the
    CLI's ``init`` frame for it is read there. The briefing floor's notice and the
    connectors' first reading come off it as they do in ``run``, and its id is
    checked.
    """
    from pptmstr.driver import resume_briefing_notice
    from pptmstr.intents import ConnectorsPolled

    init = _init(_RESUMED_ID, "2.1.200")
    init.data["mcp_servers"] = [{"name": "slack", "status": "connected"}]
    session = _resumed_into_the_drain(monkeypatch, [init])

    polled = [i for i in session.bridge.drain() if isinstance(i, ConnectorsPolled)]
    assert [[(r.name, r.connection) for r in p.readings] for p in polled] == [
        [("slack", "connected")]
    ]
    notice = resume_briefing_notice("2.1.200")
    assert notice is not None
    assert session.transcript.text().count(notice) == 1
    assert session._identity_confirmed


def test_a_result_naming_another_session_read_while_the_lead_waits_fails_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.intents import AgentFinished

    other = "99999999-8888-7777-6666-555555555555"
    session = _resumed_into_the_drain(monkeypatch, [result(session_id=other)])

    (finished,) = [
        i
        for i in session.bridge.drain()
        if isinstance(i, AgentFinished) and i.node_id == session.node_id
    ]
    assert finished.state is AgentState.FAILED
    assert finished.error is not None and other in finished.error


def test_a_root_turn_that_fails_while_the_lead_waits_ends_the_session_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    drain-result: a released turn of the root's that errors inside the drain is a
    standing failure exactly as it is in ``run``'s loop. The drain's end does not
    say the root is awaiting input over it, and the stream's close re-asserts it
    rather than ending the session DONE.
    """
    from pptmstr.intents import AgentFinished, StateChanged

    failed = result(
        session_id=_RESUMED_ID, is_error=True, subtype="error_during_execution", errors=["boom"]
    )
    session = _resumed_into_the_drain(monkeypatch, [_init(_RESUMED_ID, "2.1.300"), failed])

    root = [i for i in session.bridge.drain() if i.node_id == session.node_id]
    finished = [i for i in root if isinstance(i, AgentFinished)]
    assert [f.state for f in finished] == [AgentState.FAILED, AgentState.FAILED]
    assert finished[-1] is finished[0], "the held failure is re-asserted, not a new one"
    assert finished[-1].error is not None and "boom" in finished[-1].error
    assert not [
        i for i in root if isinstance(i, StateChanged) and i.state is AgentState.AWAITING_INPUT
    ]


def test_a_root_turn_that_answers_while_the_lead_waits_clears_a_standing_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The other half of holding it as ``run`` does: a good result read in the
    drain clears the failure an earlier one left standing, so what ends the
    session is the stream's own end, nobody having closed it, and not that
    failure.
    """
    from pptmstr.driver import _UNASKED_EXIT
    from pptmstr.intents import AgentFinished, StateChanged

    failed = result(session_id=_RESUMED_ID, is_error=True, subtype="error_during_execution")
    session = _resumed_into_the_drain(monkeypatch, [failed, result(session_id=_RESUMED_ID)])

    root = [i for i in session.bridge.drain() if i.node_id == session.node_id]
    finished = [i for i in root if isinstance(i, AgentFinished)]
    assert [f.state for f in finished] == [AgentState.FAILED, AgentState.FAILED]
    assert finished[-1] is not finished[0] and finished[-1].error == _UNASKED_EXIT
    # The good result, with the worker still live, moves the row off FAILED to
    # SUPERVISING, as ``run``'s loop says it after a lead turn that leaves workers.
    after_failure = root[root.index(finished[0]) + 1 :]
    states = [i.state for i in after_failure if isinstance(i, StateChanged)]
    assert states[0] is AgentState.SUPERVISING


def _closed_with_a_worker_live(
    monkeypatch: pytest.MonkeyPatch, lead_result: ResultMessage, then: list[object]
) -> AgentSession:
    """
    Run a resumed session whose lead turn ends on ``lead_result`` with a worker
    live, feed ``then``, and end the stream once. A good ``lead_result`` puts
    ``then`` and the end in ``_await_subagents``; an error one leaves a failure
    standing, so there is no drain and ``run``'s loop reads them.

    ``_Turns`` has one end marker on one shared queue, and a read after it is taken
    waits for good: the run must end on the one end, wherever it was read.
    """
    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="carry on", resume=_RESUMED_ID)

    async def main() -> None:
        running = asyncio.ensure_future(session.run())
        await _quiet()
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0
        await client.feed.put(lead_result)
        await _quiet()
        session.bridge.drain()
        for message in then:
            await client.feed.put(message)
        await client.feed.put(None)
        await asyncio.wait_for(running, timeout=2.0)

    asyncio.run(main())
    return session


def test_a_stream_that_ends_while_the_lead_waits_ends_the_run_on_that_one_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    drain-eos: the drain takes the stream's end, and ``run`` goes to its close
    without reading again, so the session ends once: FAILED, nobody having
    closed it, and its worker with it.
    """
    from pptmstr.driver import _UNASKED_EXIT

    session = _closed_with_a_worker_live(monkeypatch, result(session_id=_RESUMED_ID), [])

    emitted = session.bridge.drain()
    root = [i for i in emitted if isinstance(i, AgentFinished) and i.node_id == session.node_id]
    assert [(f.state, f.error) for f in root] == [(AgentState.FAILED, _UNASKED_EXIT)]
    (worker,) = [
        i
        for i in emitted
        if isinstance(i, AgentFinished) and i.node_id == (session.session_id, "worker")
    ]
    # The root's failure is the one row: the worker ends with its session.
    assert worker.state is AgentState.CANCELLED
    assert worker.error is not None and "closed" in worker.error
    assert session._live_subagents == set() and session._given_up == {}


@pytest.mark.parametrize("in_the_drain", [True, False])
def test_workers_end_the_same_whichever_loop_reads_the_close(
    monkeypatch: pytest.MonkeyPatch, in_the_drain: bool
) -> None:
    """
    drain-eos: with a root failure standing when the stream closes, the worker
    ends CANCELLED with the session (``_settle_subagents_at_run_end``) whether
    the drain read the close or ``run``'s loop did.
    """
    from pptmstr.intents import TopicChanged
    from pptmstr.model import ENDED_WITH_SESSION_TOPIC

    failed = result(
        session_id=_RESUMED_ID, is_error=True, subtype="error_during_execution", errors=["boom"]
    )
    if in_the_drain:
        session = _closed_with_a_worker_live(monkeypatch, result(session_id=_RESUMED_ID), [failed])
    else:
        session = _closed_with_a_worker_live(monkeypatch, failed, [])

    emitted = session.bridge.drain()
    root = [i for i in emitted if isinstance(i, AgentFinished) and i.node_id == session.node_id]
    assert root[-1].state is AgentState.FAILED
    node = (session.session_id, "worker")
    (worker,) = [i for i in emitted if isinstance(i, AgentFinished) and i.node_id == node]
    assert worker.state is AgentState.CANCELLED
    topics = [i.topic for i in emitted if isinstance(i, TopicChanged) and i.node_id == node]
    assert topics == [ENDED_WITH_SESSION_TOPIC]


def test_the_briefing_floor_notice_is_said_once_across_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The CLI sends an ``init`` frame before every turn
    (notes/2026-10-16-does-the-cli-start-turns-unprompted.md), and a resumed
    session on a CLI below the floor is told so once, not once per turn.
    """
    from pptmstr.driver import resume_briefing_notice

    old = "2.1.200"
    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="carry on", resume=_RESUMED_ID)

    async def main() -> None:
        running = asyncio.ensure_future(session.run())
        await _quiet()
        await client.feed.put(_init(_RESUMED_ID, old))
        await client.feed.put(result(session_id=_RESUMED_ID))
        await _quiet()
        await session.send("and again")
        await client.feed.put(_init(_RESUMED_ID, old))
        await client.feed.put(result(session_id=_RESUMED_ID))
        await _quiet()
        await client.feed.put(None)
        await running

    asyncio.run(main())
    notice = resume_briefing_notice(old)
    assert notice is not None
    assert session.transcript.text().count(notice) == 1
    assert len(client.asked) == 2, "two turns were asked for, each with its own init frame"


def test_the_tool_name_map_holds_only_calls_still_waiting_for_a_result() -> None:
    from claude_agent_sdk import AssistantMessage, ToolUseBlock

    from pptmstr.driver import Translator

    session = _connected_session()
    translator = Translator(session.node_id, session.transcript)
    translator.handle(
        AssistantMessage(
            content=[
                ToolUseBlock(id="tu-a", name="Read", input={}),
                ToolUseBlock(id="tu-b", name="Read", input={}),
            ],
            model="m",
        )
    )
    translator.handle(_results(("tu-a", False)))
    assert translator._tool_names == {"tu-b": "Read"}
    translator.handle(_results(("tu-b", False), ("tu-b", False)))
    assert translator._tool_names == {}
    assert "Read" in translator.transcript.text()


def test_an_admitted_name_holding_a_double_underscore_matches_its_tools() -> None:
    """
    Admission takes any string, so a name may hold ``__``; split at the first one
    it would never match. Matched against the admitted names, the longer of two
    that both prefix a tool wins.
    """
    session = _connected_session("my__server", "my")
    assert session._connector_of("mcp__my__server__post") == "my__server"
    assert session._connector_of("mcp__my__post") == "my"
    assert session._connector_of("mcp__myother__post") is None
    assert session._connector_of("mcp__my") is None


def test_the_init_frame_is_the_first_reading_and_a_spaced_name_matches_its_tools() -> None:
    from claude_agent_sdk import SystemMessage

    session = _connected_session("claude.ai Asana")
    session._note_connectors_init(
        SystemMessage(
            subtype="init",
            data={"mcp_servers": [{"name": "claude.ai Asana", "status": "pending"}]},
        )
    )
    (first,) = _polled(session.bridge)
    assert [(r.name, r.connection) for r in first.readings] == [("claude.ai Asana", "pending")]
    assert session._connector_of("mcp__claude_ai_Asana__create_task") == "claude.ai Asana"
    assert session._connector_of("mcp__pptmstr__read_board") is None


def test_only_an_admitted_connector_is_reconnected_and_toggle_is_never_called() -> None:
    """The property: a name outside ``Session.connectors`` reaches no client call."""
    import asyncio as aio

    class _Reconnecting(_StatusClient):
        def __init__(self) -> None:
            super().__init__({"mcpServers": []})
            self.reconnected: list[str] = []
            self.toggled: list[object] = []

        async def reconnect_mcp_server(self, name: str) -> None:
            self.reconnected.append(name)

        async def toggle_mcp_server(self, *args: object) -> None:  # pragma: no cover
            self.toggled.append(args)

    session = _connected_session("slack")
    client = _Reconnecting()

    async def run() -> tuple[str | None, str | None, str | None]:
        not_running = await session.reconnect_connector("slack")
        session._client = client
        async with session._connector_poll():
            refused = await session.reconnect_connector("pptmstr")
            done = await session.reconnect_connector("slack")
            await aio.sleep(0.01)
        return not_running, refused, done

    not_running, refused, done = aio.run(run())
    assert not_running == "the session is not running"
    assert refused == "'pptmstr' is not a connector admitted to this session"
    assert done is None
    assert client.reconnected == ["slack"] and client.toggled == []
    # A status read follows the reconnect, so the card shows what came of it.
    assert client.reads == 1


def test_nothing_in_pptmstr_calls_toggle_mcp_server() -> None:
    import re
    from pathlib import Path

    import pptmstr

    root = Path(pptmstr.__file__).parent
    for source in root.rglob("*.py"):
        assert not re.search(r"\.toggle_mcp_server\(", source.read_text()), source


def test_the_containment_notice_says_what_a_linked_worktree_adds() -> None:
    """
    The notice's "a write outside ... is denied" carries the briefing's own
    sentence for a linked worktree, so the two cannot disagree about it.
    """
    from pptmstr.driver import LastRan, mode_change_notice
    from pptmstr.templates import SANDBOX_WORKTREE_WRITES

    moved = mode_change_notice(LastRan(Policy.STRICT, False), Policy.STRICT, True, "/b")
    assert moved is not None
    assert f"a write outside `/b` is denied. {SANDBOX_WORKTREE_WRITES}" in moved
    uncontained = mode_change_notice(LastRan(Policy.STRICT, True), Policy.STRICT, False)
    assert uncontained is not None and SANDBOX_WORKTREE_WRITES not in uncontained


# -- sb-5: a notice and an operator prompt never reach the CLI queued together ----------


class _Turns:
    """
    A connected client whose stream the test feeds, one message at a time, and
    which keeps every prompt it was handed in order.

    Models only what the driver can observe of the CLI: what it was asked, and the
    messages the test chooses to say came back.
    """

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.feed: asyncio.Queue[object] = asyncio.Queue()

    async def __aenter__(self) -> _Turns:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def query(self, prompt: str, session_id: str = "default") -> None:
        self.asked.append(prompt)

    async def get_context_usage(self) -> dict[str, Any]:
        raise RuntimeError("no CLI attached")

    async def receive_messages(self) -> AsyncIterator[object]:
        while True:
            message = await self.feed.get()
            if message is None:
                return
            yield message


def _working(text: str = "working") -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text=text)], model="m")


async def _quiet() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


def _authors_queued_together(asked: list[str], ended: int) -> bool:
    """
    Whether the prompts handed after the ``ended``-th one (every one before it
    has had its turn end) hold both pptmstr's words and the operator's.
    """
    from pptmstr.waketext import PPTMSTR_SAYS

    waiting = asked[ended:]
    ours = [p.startswith(PPTMSTR_SAYS) for p in waiting]
    return any(ours) and not all(ours)


def _run_turns(
    monkeypatch: pytest.MonkeyPatch,
    scenario: Any,
    policy: Policy = Policy.STRICT,
    containment: str | None = None,
) -> _Turns:
    """
    Run a session under ``policy`` on a ``_Turns`` client, ``scenario(session,
    client)`` driving it. A scenario that needs a live notice due is run above
    ``STRICT`` and narrows, the one live move a running session takes.
    """
    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(Bridge(), task="first", cwd="/w", policy=policy, containment=containment)

    async def main() -> None:
        running = asyncio.ensure_future(session.run())
        await _quiet()
        try:
            await scenario(session, client)
        finally:
            await client.feed.put(None)
            await running

    asyncio.run(main())
    return client


def test_a_live_notice_and_an_operator_prompt_typed_mid_turn_go_as_separate_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    builder-67's scenario on sb-4. The operator moves the gate while a turn runs,
    so its notice is due, and types a message before the turn ends. Handed to the
    CLI together, both would sit in its queue and be taken as one entry opening
    with pptmstr's sentence. Each goes only once nothing of the other author's is
    waiting: the notice at the turn's end, the operator's message at the notice's.
    """
    from pptmstr.waketext import PPTMSTR_SAYS

    async def scenario(session: AgentSession, client: _Turns) -> None:
        assert client.asked == ["first"]
        await client.feed.put(_working())
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert await session.send("second") is Sent.HELD
        await _quiet()
        assert not _authors_queued_together(client.asked, 0)
        assert client.asked == ["first"], "the turn under way is the operator's"

        await client.feed.put(result())
        await _quiet()
        assert client.asked[1].startswith(PPTMSTR_SAYS), "the notice, at the turn's end"
        assert client.asked[2:] == []
        assert not _authors_queued_together(client.asked, 1)

        await client.feed.put(_working("read it"))
        await client.feed.put(result())
        await _quiet()
        assert client.asked[2:] == ["second"]

    _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)


def test_two_operator_prompts_typed_mid_turn_go_to_the_cli_at_once_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same-author prompts are not held: the CLI queues them as it always did."""

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _quiet()
        assert await session.send("second") is Sent.HANDED
        assert await session.send("third") is Sent.HANDED
        assert client.asked == ["first", "second", "third"]

    _run_turns(monkeypatch, scenario)


def test_a_notice_due_while_the_session_is_idle_goes_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pptmstr.waketext import PPTMSTR_SAYS

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await client.feed.put(result())
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert len(client.asked) == 2 and client.asked[1].startswith(PPTMSTR_SAYS)
        # And the operator's next message waits for the notice's turn.
        assert await session.send("second") is Sent.HELD
        assert client.asked[2:] == []
        await client.feed.put(result())
        await _quiet()
        assert client.asked[2:] == ["second"]

    _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)


def test_a_result_the_cli_marks_as_its_own_still_ends_the_turn_in_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    An injected turn's result (its ``origin`` names a task-notification) ends
    the turn in progress, the operator's here, and the notice held behind it
    goes. On CLI 2.1.300 a prompt handed while a turn runs joins it if a tool result
    follows, and otherwise runs next as a turn of its own (measured 2026-11-30,
    ``scripts/verify_mid_turn_query.py --mode order`` and ``--mode last-reply``,
    cmd-20261130T154732Z-ccc5e6ec3c34). So a result ends the turn in progress
    whatever its origin, and where our prompt went is settled by what was read
    after its hand-over (rule D, ``Outbox``), not by the result's origin. Kept
    by origin, a prompt that joined an injected turn would be owed a result
    forever (rv-sf-outbox), and one did: handed after a task-notification turn's
    ``init`` and before its tool call, a prompt joined that turn and its one
    result carried the injected ``origin`` (``--mode injected``,
    cmd-20261130T195428Z-fe2a4b99b24a).
    """
    from pptmstr.waketext import PPTMSTR_SAYS

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert client.asked == ["first"], "sb-4: not into the operator's turn"
        await client.feed.put(result(origin={"kind": "task-notification"}))
        await _quiet()
        assert client.asked[1].startswith(PPTMSTR_SAYS)

    _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)


def test_an_operator_prompt_still_held_when_the_stream_ends_says_it_was_not_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    And its ``on_handed`` is never called (sb-6): the shell records nothing as
    sent that never reached the CLI.
    """
    sessions: list[AgentSession] = []
    handed: list[str] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        sessions.append(session)
        await client.feed.put(_working())
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert await session.send("second", lambda: handed.append("second")) is Sent.HELD

    client = _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)
    assert client.asked == ["first"]
    text = sessions[0].transcript.text()
    assert "> second" in text and "not sent" in text
    assert handed == []


def test_a_held_operator_prompt_is_told_handed_once_when_it_goes_and_not_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    sb-6: ``send`` answers ``HELD`` and calls nothing while the prompt waits
    behind the notice; the release hands it over and calls ``on_handed`` once,
    and a later result calls it no more.
    """
    handed: list[str] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert await session.send("second", lambda: handed.append("second")) is Sent.HELD
        await client.feed.put(result())
        await _quiet()
        assert handed == [] and "second" not in client.asked, "the notice's turn is under way"

        await client.feed.put(result())
        await _quiet()
        assert client.asked[-1] == "second" and handed == ["second"]
        await client.feed.put(result())
        await _quiet()
        assert handed == ["second"]

    _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)


def _resumed_under_a_new_gate(
    monkeypatch: pytest.MonkeyPatch, scenario: Any
) -> tuple[_Turns, list[list[str]]]:
    """
    A resume whose rung moved since its last run, so a notice goes ahead of
    its opening and the outbox holds the opening behind the notice's turn, run
    on a ``_Turns`` client with ``scenario(session, client)`` driving it; and
    what the client had been asked each time ``on_started`` was called.
    """
    from pptmstr.driver import LastRan

    client = _Turns()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: client)
    monkeypatch.setattr("pptmstr.driver.tag_session", lambda *a, **k: None)
    session = AgentSession(
        Bridge(),
        task="carry on",
        resume="sess-old",
        policy=Policy.PERMISSIVE,
        last_ran=LastRan(Policy.STRICT, False),
        cwd="/w",
    )
    started: list[list[str]] = []
    session.on_started = lambda: started.append(list(client.asked))

    async def main() -> None:
        running = asyncio.ensure_future(session.run())
        await _quiet()
        try:
            await scenario(session, client)
        finally:
            await client.feed.put(None)
            await running

    asyncio.run(main())
    return client, started


def test_an_opening_held_behind_a_resume_notice_is_said_started_only_when_handed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    sb-7: ``on_started`` is what the shell records the opening as sent from
    (``app._note_started``), so it is called at the opening's hand-over, once,
    and not while the notice's turn holds it.
    """
    from pptmstr.waketext import PPTMSTR_SAYS

    async def scenario(session: AgentSession, client: _Turns) -> None:
        assert len(client.asked) == 1 and client.asked[0].startswith(PPTMSTR_SAYS)
        await client.feed.put(_working("read the notice"))
        await _quiet()
        assert client.asked[1:] == []
        await client.feed.put(result(session_id="sess-old"))
        await _quiet()
        assert client.asked[1:] == ["carry on"]
        await client.feed.put(result(session_id="sess-old"))
        await _quiet()

    client, started = _resumed_under_a_new_gate(monkeypatch, scenario)

    assert client.asked[1:] == ["carry on"]
    assert len(started) == 1 and started[0][1:] == ["carry on"]


def test_an_opening_still_held_when_the_run_ends_is_never_said_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    sb-7: the run ends inside the notice's turn, so the opening never reached
    the CLI, and nothing records it as sent.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working("read the notice"))
        await _quiet()

    client, started = _resumed_under_a_new_gate(monkeypatch, scenario)

    assert len(client.asked) == 1 and "carry on" not in client.asked
    assert started == []


def test_what_became_of_a_send_is_no_truth_value() -> None:
    with pytest.raises(TypeError):
        bool(Sent.HELD)


def test_a_notice_due_behind_a_joined_operator_prompt_goes_at_the_turns_one_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The operator's second message, typed during a tool call, joined the turn
    under way beside its tool result (CLI 2.1.300, ``Outbox``): the CLI sends one
    result for both. The notice due after it waits for that result, so it does
    not join the operator's turn, and goes then, not at a second result that
    never comes. The stream is the measured joined shape (``--mode order``): a
    prompt with no tool result after it runs as its own turn instead (rule D).
    """
    from pptmstr.waketext import PPTMSTR_SAYS

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(
            AssistantMessage(
                content=[ToolUseBlock(id="t1", name="Read", input={"file_path": "/w/x"})],
                model="m",
            )
        )
        await _quiet()
        assert await session.send("second") is Sent.HANDED
        session.set_policy(Policy.STRICT)
        await _quiet()
        assert client.asked == ["first", "second"]

        await client.feed.put(UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="x")]))
        await client.feed.put(_working("went on"))
        await client.feed.put(result())
        await _quiet()
        assert client.asked[2].startswith(PPTMSTR_SAYS)

    _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)


def test_held_prompts_go_while_the_session_waits_on_its_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The wiring in the sub-agent drain: a result read there lets a held prompt go,
    and one held for the lead's own result goes before the drain, not after it.
    """
    from pptmstr.waketext import PPTMSTR_SAYS

    async def scenario(session: AgentSession, client: _Turns) -> None:
        await client.feed.put(_working())
        await _quiet()
        session.set_policy(Policy.STRICT)
        await _quiet()
        session._live_subagents.add("worker")
        session._subagent_seen_at["worker"] = time.monotonic() + 3600.0

        await client.feed.put(result())
        await _quiet()
        assert client.asked[1].startswith(PPTMSTR_SAYS), "before the drain"
        assert await session.send("second") is Sent.HELD
        assert client.asked[2:] == []

        await client.feed.put(result())
        await _quiet()
        assert client.asked[2:] == ["second"], "released inside the drain"
        session._live_subagents.clear()
        await client.feed.put(_working("done"))
        await _quiet()

    _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)


# -- a running process's level is never raised (B5) --------------------------

_LADDER = tuple(Policy)
_UP = [(a, b) for a in _LADDER for b in _LADDER if _LADDER.index(b) > _LADDER.index(a)]
_DOWN = [(a, b) for a in _LADDER for b in _LADDER if _LADDER.index(b) < _LADDER.index(a)]


@pytest.mark.parametrize(("start", "target"), _UP)
def test_a_running_session_refuses_every_move_up_the_ladder(
    monkeypatch: pytest.MonkeyPatch, start: Policy, target: Policy
) -> None:
    """
    Contained, so the containment guard would admit every rung and the refusal
    can only be the running one. The policy is where it was after the raise,
    and no notice is asked for, since nothing moved.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        with pytest.raises(WidenedWhileRunning):
            session.set_policy(target)
        assert session.policy is start
        await _quiet()
        assert client.asked == ["first"]

    _run_turns(monkeypatch, scenario, start, SANDBOX)


@pytest.mark.parametrize(("start", "target"), _DOWN)
def test_a_running_session_is_narrowed_live_on_every_move_down(
    monkeypatch: pytest.MonkeyPatch, start: Policy, target: Policy
) -> None:
    """The brake's first half: in force at once, on a session that is running."""

    async def scenario(session: AgentSession, client: _Turns) -> None:
        session.set_policy(target)
        assert session.policy is target
        assert session._policy_for(None) is target

    _run_turns(monkeypatch, scenario, start, SANDBOX)


def test_a_session_narrowed_while_running_is_refused_the_rung_it_started_under(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    The refusal is of any move up from where the gate is now, not of a move
    above the rung the process started under: two narrowings are taken, and
    the way back up either step is refused.
    """

    async def scenario(session: AgentSession, client: _Turns) -> None:
        session.set_policy(Policy.PERMISSIVE)
        session.set_policy(Policy.STRICT)
        for rung in (Policy.PERMISSIVE, Policy.AUTONOMOUS):
            with pytest.raises(WidenedWhileRunning):
                session.set_policy(rung)
            assert session.policy is Policy.STRICT

    _run_turns(monkeypatch, scenario, Policy.AUTONOMOUS, SANDBOX)


def test_a_move_to_the_level_a_running_session_holds_is_not_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``set_policy``'s idempotence holds for a running session too."""

    async def scenario(session: AgentSession, client: _Turns) -> None:
        session.set_policy(Policy.PERMISSIVE)
        assert session.policy is Policy.PERMISSIVE

    _run_turns(monkeypatch, scenario, Policy.PERMISSIVE)


def test_the_rung_is_fixed_before_the_options_are_built(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    The prompts are built from ``policy`` in ``_options``, so a widening that
    could still land there would start the process told one rung and gated at
    another. A widening asked from inside ``_options`` is refused.
    """
    built = AgentSession._options
    refused: list[bool] = []

    def options(self: AgentSession) -> Any:
        try:
            self.set_policy(Policy.PERMISSIVE)
        except WidenedWhileRunning:
            refused.append(True)
        return built(self)

    monkeypatch.setattr(AgentSession, "_options", options)

    async def scenario(session: AgentSession, client: _Turns) -> None:
        assert session.policy is Policy.STRICT

    _run_turns(monkeypatch, scenario)
    assert refused == [True]


def test_a_session_whose_run_ended_is_widened_as_one_that_never_ran(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    No process is left whose level could be raised, and ``app._move_unrun``
    moves such an object live. Asked of a run that ended normally and of one
    whose client raised, since the mark is cleared in ``run``'s ``finally``.
    """
    sessions: list[AgentSession] = []

    async def scenario(session: AgentSession, client: _Turns) -> None:
        sessions.append(session)

    _run_turns(monkeypatch, scenario)
    sessions[0].set_policy(Policy.PERMISSIVE)
    assert sessions[0].policy is Policy.PERMISSIVE

    class _Dies(_Turns):
        async def receive_messages(self) -> Any:
            raise RuntimeError("the transport went away")
            yield  # pragma: no cover

    dies = _Dies()
    monkeypatch.setattr("pptmstr.driver.ClaudeSDKClient", lambda **_: dies)
    died = AgentSession(Bridge(), task="first", cwd="/w")
    asyncio.run(died.run())
    assert "the transport went away" in died.transcript.text()
    died.set_policy(Policy.PERMISSIVE)
    assert died.policy is Policy.PERMISSIVE
