from __future__ import annotations

import json
from pathlib import Path

import pytest

from perf_benchmark.application import _build_normalizer
from perf_benchmark.config import DatasetConfig
from perf_benchmark.core.models import ChatInput, CompletionInput
from perf_benchmark.datasets.costrict import CostrictNormalizer
from perf_benchmark.datasets.readers import RawRecord


def _sse(*objects: dict) -> str:
    frames = [f"data: {json.dumps(value)}" for value in objects]
    return "\n".join([*frames, "data: [DONE]"])


def test_costrict_normalizes_chat_body_and_sse_usage() -> None:
    row = {
        "id": "chat-1",
        "request_body": json.dumps(
            {
                "messages": [
                    {"role": "system", "content": "Be precise"},
                    {"role": "user", "content": "Explain the failure"},
                ]
            }
        ),
        "response_body": _sse(
            {"choices": [{"delta": {"content": "Because"}}]},
            {
                "choices": [],
                "usage": {"prompt_tokens": 21, "completion_tokens": 7},
            },
        ),
    }

    normalized = CostrictNormalizer().normalize(RawRecord(row, "fixture:chat"))

    assert isinstance(normalized.input, ChatInput)
    assert [(item.role, item.content) for item in normalized.input.messages] == [
        ("system", "Be precise"),
        ("user", "Explain the failure"),
    ]
    assert normalized.expected_input_tokens == 21
    assert normalized.expected_output_tokens == 7


def test_costrict_prefers_compressed_messages_and_row_usage() -> None:
    row = {
        "id": "compressed-1",
        "request_body": {"prompt": "stale prompt"},
        "compressed_prompt": [{"role": "user", "content": "Compact context"}],
        "response_content": "recorded response text",
        "usage": {"prompt_tokens": 5, "completion_tokens": 3},
    }

    normalized = CostrictNormalizer().normalize(
        RawRecord(row, "fixture:compressed")
    )

    assert isinstance(normalized.input, ChatInput)
    assert normalized.input.messages[0].content == "Compact context"
    assert normalized.expected_input_tokens == 5
    assert normalized.expected_output_tokens == 3


def test_costrict_normalizes_completion_prompt() -> None:
    row = {
        "id": "completion-1",
        "request_body": {"prompt": "Complete this function"},
        "response_body": _sse(
            {"choices": [{"text": "return 1"}]},
            {
                "choices": [],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2},
            },
        ),
    }

    normalized = CostrictNormalizer().normalize(
        RawRecord(row, "fixture:completion")
    )

    assert normalized.input == CompletionInput("Complete this function")
    assert normalized.expected_input_tokens == 4
    assert normalized.expected_output_tokens == 2


def test_costrict_preserves_zero_usage_and_response_content_fallback() -> None:
    row = {
        "id": "zero-output",
        "request_body": {"prompt": "No output expected", "max_tokens": 99},
        "response_body": None,
        "response_content": "recorded response",
        "usage": {"prompt_tokens": 3, "completion_tokens": 0},
    }

    normalized = CostrictNormalizer().normalize(RawRecord(row, "fixture:zero"))

    assert normalized.expected_input_tokens == 3
    assert normalized.expected_output_tokens == 0


def test_costrict_requires_a_recorded_response() -> None:
    with pytest.raises(ValueError, match="response"):
        CostrictNormalizer().normalize(
            RawRecord(
                {"request_body": {"prompt": "missing response"}},
                "fixture:missing",
            )
        )


def test_costrict_adapter_is_available_to_application(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=tmp_path / "costrict.jsonl",
        work_dir=tmp_path / "work",
        adapter="costrict",
    )

    normalizer = _build_normalizer(config)

    assert isinstance(normalizer, CostrictNormalizer)
