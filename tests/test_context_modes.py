from __future__ import annotations

from dataclasses import replace

import pytest

from perf_benchmark.core.models import (
    ChatInput,
    CompletionInput,
    ContextMode,
    ExecutionSequence,
    MediaReference,
    Message,
    RequestTemplate,
    Turn,
    TextPart,
    WorkloadView,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.datasets.preparation.context import prepare_context_unit
from perf_benchmark.datasets.preparation.serde import request_from_json, request_to_json
from perf_benchmark.engine.policies.session import (
    AppendActualOutputPolicy,
    ContextState,
    RecordedContextPolicy,
)


def _turn() -> Turn:
    return Turn(
        "turn-0",
        0,
        RequestTemplate(
            source_request_id="source-0",
            input=ChatInput(messages=(Message("user", "hello"),)),
            expected_input_tokens=1,
            max_output_tokens=1,
        ),
    )


def _session(*turns: Turn) -> ExecutionSequence:
    return ExecutionSequence(
        sequence_id="conversation",
        workload_view=WorkloadView.SESSION,
        session_key="conversation",
        turns=turns,
    )


def _result(turn: Turn, *, outcome=RequestOutcome.SUCCESS, text: str = "answer") -> RequestResult:
    return RequestResult(
        spec=RequestSpec(
            "run", "trial", "request", "attempt", "source-0", "session", turn.turn_id,
            turn.request.input, turn.request.max_output_tokens,
        ),
        outcome=outcome,
        scheduled_offset_ns=0,
        started_offset_ns=0,
        first_output_offset_ns=1 if outcome is RequestOutcome.SUCCESS else None,
        completed_offset_ns=2,
        generated_text=text,
    )


def test_live_context_does_not_mutate_during_build_or_retry() -> None:
    policy = AppendActualOutputPolicy(max_bytes=1024)
    state = ContextState(session_id="session", unit_id="unit")
    turn = _turn()

    first = policy.build(state, turn)
    retry = policy.build(state, turn)

    assert first.messages == (Message("user", "hello"),)
    assert retry.messages == first.messages
    assert state.messages == []
    assert state.bytes_used == 0

    policy.on_result(state, turn, _result(turn, outcome=RequestOutcome.HTTP_ERROR))
    assert state.messages == []
    policy.on_result(state, turn, _result(turn, text=""))
    assert state.messages == [
        Message("user", "hello"),
        Message("assistant", ""),
    ]


def test_recorded_context_dispatches_arbitrary_prepared_snapshot_unchanged() -> None:
    request = CompletionInput("complete prepared snapshot")
    turn = _turn()
    turn = replace(turn, request=replace(turn.request, input=request))
    state = ContextState(session_id="session", unit_id="unit")

    dispatched = RecordedContextPolicy().build(state, turn)

    assert dispatched is request
    assert state.messages == []
    assert state.bytes_used == 0


def test_live_context_rejects_non_text_turns_at_preparation_boundary() -> None:
    policy = AppendActualOutputPolicy(max_bytes=1024)
    turn = replace(
        _turn(),
        request=RequestTemplate(
            source_request_id="source-0",
            input=ChatInput(messages=(Message("system", "do this"), Message("user", "hello"))),
            expected_input_tokens=1,
            max_output_tokens=1,
        ),
    )

    with pytest.raises(ValueError, match="live text"):
        policy.validate_turn(turn)


def test_preparation_keeps_recorded_snapshots_and_prepares_only_live_user_input() -> None:
    first = _turn()
    second = replace(
        first,
        turn_id="turn-1",
        ordinal=1,
        request=replace(
            first.request,
            source_request_id="source-1",
            input=ChatInput(
                messages=(
                    Message("user", "hello"),
                    Message("assistant", "recorded answer"),
                    Message("user", "continue"),
                )
            ),
        ),
    )
    session = _session(first, second)

    recorded = prepare_context_unit(
        session,
        context_mode=ContextMode.RECORDED_SNAPSHOT,
        live_text_eligible=False,
    )
    live = prepare_context_unit(
        session,
        context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
        live_text_eligible=True,
        recorded_answers={"source-0": "first answer", "source-1": "current answer"},
    )

    assert recorded is session
    assert recorded.turns[1].request.input.messages == second.request.input.messages
    assert [turn.request.input.messages for turn in live.turns] == [
        (Message("user", "hello"),),
        (Message("user", "continue"),),
    ]
    assert live.turns[1].request.expected_input_tokens is None
    assert live.turns[0].request.metadata["recorded_answer_reference"] == "first answer"
    assert live.turns[1].request.metadata["recorded_answer_reference"] == "current answer"
    reopened = request_from_json(request_to_json(live.turns[1].request))
    assert reopened.input.messages == (Message("user", "continue"),)
    assert reopened.expected_input_tokens is None
    assert reopened.metadata["recorded_answer_reference"] == "current answer"


def test_live_reference_answers_follow_materialized_turn_identity() -> None:
    first = replace(
        _turn(),
        turn_id="turn-a",
        request=replace(_turn().request, source_request_id="source-a"),
    )
    second = replace(
        first,
        turn_id="turn-b",
        ordinal=1,
        request=replace(
            first.request,
            source_request_id="source-b",
            input=ChatInput(
                messages=(
                    Message("user", "first"),
                    Message("assistant", "snapshot answer"),
                    Message("user", "second"),
                )
            ),
        ),
    )
    final = replace(
        second,
        turn_id="turn-c",
        ordinal=2,
        request=replace(
            second.request,
            source_request_id="source-c",
            input=ChatInput(
                messages=(
                    Message("user", "first"),
                    Message("assistant", "snapshot answer"),
                    Message("user", "second"),
                    Message("assistant", "snapshot answer 2"),
                    Message("user", "final"),
                )
            ),
        ),
    )
    prepared = prepare_context_unit(
        _session(first, second, final),
        context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
        live_text_eligible=True,
        recorded_answers={
            "source-a": "historical first",
            "source-b": "historical second",
            "source-c": "historical final",
        },
    )

    assert [
        turn.request.metadata["recorded_answer_reference"]
        for turn in prepared.turns
    ] == ["historical first", "historical second", "historical final"]
    assert all(turn.request.expected_input_tokens is None for turn in prepared.turns)
    assert [turn.request.input.messages for turn in prepared.turns] == [
        (Message("user", "hello"),),
        (Message("user", "second"),),
        (Message("user", "final"),),
    ]
    reopened = tuple(
        request_from_json(request_to_json(turn.request)) for turn in prepared.turns
    )
    assert [request.metadata["recorded_answer_reference"] for request in reopened] == [
        "historical first",
        "historical second",
        "historical final",
    ]


def test_preparation_rejects_live_mode_without_explicit_profile_capability() -> None:
    with pytest.raises(ValueError, match="ShareGPT and LooGLE Session Views"):
        prepare_context_unit(
            _session(_turn()),
            context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
            live_text_eligible=False,
        )


@pytest.mark.parametrize("recorded_answers", [None, {}])
def test_preparation_requires_each_canonical_recorded_answer_fact(
    recorded_answers,
) -> None:
    with pytest.raises(ValueError, match="recorded answer reference"):
        prepare_context_unit(
            _session(_turn()),
            context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
            live_text_eligible=True,
            recorded_answers=recorded_answers,
        )


def test_preparation_preserves_explicit_empty_canonical_answer_fact() -> None:
    prepared = prepare_context_unit(
        _session(_turn()),
        context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
        live_text_eligible=True,
        recorded_answers={"source-0": None},
    )

    assert prepared.turns[0].request.metadata["recorded_answer_reference"] is None


@pytest.mark.parametrize(
    "input_value",
    [
        ChatInput(messages=(Message("system", "dynamic"), Message("user", "hello"))),
        ChatInput(
            messages=(Message("user", "hello", {"tool_calls": [{"id": "call"}]}),)
        ),
        ChatInput(
            messages=(Message("user", "hello"),),
            tools=({"type": "function", "function": {"name": "lookup"}},),
        ),
        ChatInput(messages=(Message("user", "hello"),), tool_choice="required"),
    ],
)
def test_preparation_rejects_structured_live_turns(input_value: ChatInput) -> None:
    turn = replace(_turn(), request=replace(_turn().request, input=input_value))

    with pytest.raises(ValueError, match="live-text-continuation"):
        prepare_context_unit(
            _session(turn),
            context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
            live_text_eligible=True,
        )


@pytest.mark.parametrize(
    "input_value",
    [
        CompletionInput("prompt"),
        ChatInput(
            messages=(
                Message(
                    "user",
                    (
                        TextPart("hello"),
                        MediaReference("image", "image.png"),
                    ),
                ),
            )
        ),
        ChatInput(messages=(Message("tool", "result"), Message("user", "continue"))),
        ChatInput(messages=(Message("user", "one"), Message("user", "two"))),
        ChatInput(messages=(Message("assistant", "answer"), Message("user", "continue"))),
        ChatInput(messages=(Message("user", "hello"), Message("assistant", "answer"))),
    ],
)
def test_preparation_rejects_other_invalid_live_turn_shapes(input_value) -> None:
    turn = replace(_turn(), request=replace(_turn().request, input=input_value))

    with pytest.raises(ValueError, match="live-text-continuation"):
        prepare_context_unit(
            _session(turn),
            context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
            live_text_eligible=True,
        )


def test_preparation_rejects_live_request_view() -> None:
    turn = _turn()
    request = ExecutionSequence(
        sequence_id="request",
        workload_view=WorkloadView.REQUEST,
        request_projection_id="request",
        turns=(turn,),
    )

    with pytest.raises(ValueError, match="Session Views"):
        prepare_context_unit(
            request,
            context_mode=ContextMode.LIVE_TEXT_CONTINUATION,
            live_text_eligible=True,
        )
