from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from perf_benchmark.core.models import (
    ChatInput,
    ConversationTraceRef,
    Message,
    RequestTemplate,
)


def test_message_is_immutable() -> None:
    message = Message(role="user", content="hello")

    with pytest.raises(FrozenInstanceError):
        message.role = "assistant"  # type: ignore[misc]


def test_request_template_requires_source_id() -> None:
    with pytest.raises(ValueError, match="source_request_id"):
        RequestTemplate(
            source_request_id="",
            input=ChatInput(messages=(Message("user", "hello"),)),
            expected_input_tokens=None,
            max_output_tokens=None,
        )


def test_conversation_reference_requires_positive_turn_count() -> None:
    with pytest.raises(ValueError, match="turn_count"):
        ConversationTraceRef(
            unit_id="session-1",
            session_key="session-1",
            user_key="user-1",
            turn_count=0,
            historical_started_at=None,
        )


def test_request_template_preserves_timezone_aware_history() -> None:
    created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    request = RequestTemplate(
        source_request_id="request-1",
        input=ChatInput(messages=(Message("user", "hello"),)),
        expected_input_tokens=3,
        max_output_tokens=8,
        historical_created_at=created_at,
    )

    assert request.historical_created_at is created_at

