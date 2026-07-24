from __future__ import annotations

from pathlib import Path

from perf_benchmark.datasets.pipeline.composition import build_dataset_components
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.config import DatasetConfig, FixedConcurrencyConfig
from perf_benchmark.datasets.io.readers import RawRecord


def test_fixed_output_policy_overrides_rows_without_buffering(tmp_path: Path) -> None:
    components = build_dataset_components(
        DatasetConfig(
            path=tmp_path / "requests.jsonl",
            format="jsonl",
            work_dir=tmp_path / "work",
            fixed_output_tokens=96,
        ),
        FixedConcurrencyConfig(concurrency=1),
    )

    normalized = components.normalizer.normalize(
        RawRecord(
            {
                "id": "request-1",
                "messages": [{"role": "user", "content": "hello"}],
                "usage": {"completion_tokens": 7},
            },
            "fixture:1",
        )
    )

    assert normalized.expected_output_tokens == 7
    transformed = components.transforms[0].apply(normalized)
    assert transformed.expected_output_tokens == 96
    assert components.transforms[0].name == "fixed-output-tokens"


def test_fixed_output_tokens_change_prepared_cache_fingerprint(tmp_path: Path) -> None:
    source = tmp_path / "requests.jsonl"
    source.write_text('{"messages":[{"role":"user","content":"hello"}]}\n')
    workload = FixedConcurrencyConfig(concurrency=1)
    first = build_dataset_components(
        DatasetConfig(
            path=source,
            format="jsonl",
            work_dir=tmp_path / "work",
            fixed_output_tokens=32,
        ),
        workload,
    )
    second = build_dataset_components(
        DatasetConfig(
            path=source,
            format="jsonl",
            work_dir=tmp_path / "work",
            fixed_output_tokens=64,
        ),
        workload,
    )

    first_pipeline = DatasetPipeline(
        first.reader,
        first.normalizer,
        first.builder,
        first.transforms,
        plugin_bindings=first.bindings,
    )
    second_pipeline = DatasetPipeline(
        second.reader,
        second.normalizer,
        second.builder,
        second.transforms,
        plugin_bindings=second.bindings,
    )
    prepare_config = DatasetPrepareConfig(work_dir=tmp_path / "work")
    assert first_pipeline.prepare(source, prepare_config).snapshot_id != second_pipeline.prepare(
        source, prepare_config
    ).snapshot_id
