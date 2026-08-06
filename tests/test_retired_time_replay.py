from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import RawRecord


def test_openai_messages_preserves_historical_timestamps() -> None:
    normalized = OpenAIMessagesNormalizer().normalize(
        RawRecord(
            {
                "id": "req-1",
                "messages": [{"role": "user", "content": "hi"}],
                "created_at": "2024-01-01T00:00:01Z",
                "completed_at": 1704067202,
            },
            "fixture.jsonl:1",
        )
    )

    assert normalized.created_at == datetime(2024, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert normalized.completed_at == datetime(2024, 1, 1, 0, 0, 2, tzinfo=timezone.utc)


def test_time_replay_has_explicit_migration_error(tmp_path) -> None:
    with pytest.raises(ValidationError, match="normalizer.kind") as captured:
        DatasetConfig(
            path=tmp_path / "history.jsonl",
            normalizer={"kind": "time-replay"},
            work_dir=tmp_path / "work",
        )
    assert "time-replay" in str(captured.value)
