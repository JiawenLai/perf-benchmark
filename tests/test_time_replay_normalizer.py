from datetime import datetime, timezone

from perf_benchmark.core.models import ChatInput, CompletionInput
from perf_benchmark.datasets.io.readers import RawRecord
from perf_benchmark.datasets.adapters.openai_completions import TimeReplayNormalizer


def test_time_replay_normalizes_completion_rows() -> None:
    normalized = TimeReplayNormalizer().normalize(
        RawRecord(
            {
                "request_id": "req-1",
                "prompt": "hello",
                "input_len": 12,
                "output_len": 7,
                "interval": 0.25,
                "timestamp": "2024-01-01T00:00:01Z",
            },
            "fixture.json:1",
        )
    )

    assert isinstance(normalized.input, CompletionInput)
    assert normalized.source_request_id == "req-1"
    assert normalized.expected_input_tokens == 12
    assert normalized.expected_output_tokens == 7
    assert normalized.created_at == datetime(2024, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert normalized.metadata["interval_seconds"] == 0.25


def test_time_replay_accepts_serialized_chat_messages() -> None:
    normalized = TimeReplayNormalizer().normalize(
        RawRecord(
            {
                "request_id": "req-2",
                "prompt": '[{"role":"user","content":"hi"}]',
                "input_len": 3,
                "output_len": 4,
                "timestamp": 1704067200,
            },
            "fixture.json:2",
        )
    )

    assert isinstance(normalized.input, ChatInput)
    assert normalized.input.messages[0].content == "hi"
