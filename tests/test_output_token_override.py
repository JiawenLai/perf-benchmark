from __future__ import annotations

from pathlib import Path

from perf_benchmark.application import _build_normalizer
from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.io.readers import RawRecord


def test_fixed_output_policy_overrides_rows_without_buffering(tmp_path: Path) -> None:
    normalizer = _build_normalizer(
        DatasetConfig(
            path=tmp_path / "requests.jsonl",
            work_dir=tmp_path / "work",
            fixed_output_tokens=96,
        )
    )

    normalized = normalizer.normalize(
        RawRecord(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"completion_tokens": 7},
            },
            "fixture:1",
        )
    )

    assert normalized.expected_output_tokens == 96
    assert "fixed-output:96" in normalizer.name
