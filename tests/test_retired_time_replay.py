import pytest
from pydantic import ValidationError

from perf_benchmark.config import DatasetConfig


def test_time_replay_has_explicit_migration_error(tmp_path) -> None:
    with pytest.raises(ValidationError, match="dataset.normalizer") as captured:
        DatasetConfig.model_validate(
            {
                "path": tmp_path / "history.jsonl",
                "normalizer": {"kind": "time-replay"},
                "work_dir": tmp_path / "work",
            }
        )
    assert "dataset.profile" in str(captured.value)
