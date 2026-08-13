from __future__ import annotations

from dataclasses import replace

import pytest

from perf_benchmark.core.models import ChatInput, Message, RequestTemplate, Turn
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.engine.session import AppendActualOutputPolicy, ContextState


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
