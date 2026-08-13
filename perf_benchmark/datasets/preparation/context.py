from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from perf_benchmark.core.models import (
    ChatInput,
    ContextMode,
    ExecutionSequence,
    WorkloadView,
)


def prepare_context_unit(
    unit: ExecutionSequence,
    *,
    context_mode: ContextMode,
    live_text_eligible: bool,
    recorded_answers: Mapping[str, object] | None = None,
) -> ExecutionSequence:
    mode = ContextMode(context_mode)
    if mode is ContextMode.RECORDED_SNAPSHOT:
        return unit
    if unit.workload_view is not WorkloadView.SESSION or not live_text_eligible:
        raise ValueError(
            "live-text-continuation is supported only for ShareGPT and LooGLE Session Views"
        )
    turns = []
    for turn in unit.turns:
        request = turn.request.input
        if not isinstance(request, ChatInput):
            raise ValueError("live-text-continuation requires pure text chat Turns")
        if request.tools or request.tool_choice is not None:
            raise ValueError("live-text-continuation rejects structured tools")
        if any(
            message.role not in {"user", "assistant"}
            or not isinstance(message.content, str)
            or bool(message.extra)
            for message in request.messages
        ):
            raise ValueError(
                "live-text-continuation rejects system messages, media, and structured message semantics"
            )
        if not request.messages or request.messages[-1].role != "user":
            raise ValueError(
                "live-text-continuation requires each Turn to end with a user message"
            )
        roles = tuple(message.role for message in request.messages)
        if roles != tuple("user" if index % 2 == 0 else "assistant" for index in range(len(roles))):
            raise ValueError(
                "live-text-continuation requires alternating user/assistant conversation history"
            )
        if recorded_answers is None:
            raise ValueError(
                "live-text-continuation requires recorded answer reference facts"
            )
        try:
            answer = recorded_answers[turn.request.source_request_id]
        except KeyError as error:
            raise ValueError(
                "live-text-continuation is missing the current Turn's recorded answer reference"
            ) from error
        turns.append(
            replace(
                turn,
                request=replace(
                    turn.request,
                    input=ChatInput(messages=(request.messages[-1],)),
                    expected_input_tokens=None,
                    metadata={
                        **dict(turn.request.metadata),
                        "recorded_answer_reference": answer,
                    },
                ),
            )
        )
    return replace(unit, turns=tuple(turns))


__all__ = ["prepare_context_unit"]
