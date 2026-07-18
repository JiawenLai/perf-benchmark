from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from perf_benchmark.config import DatasetConfig
from perf_benchmark.datasets.builders import IndependentRequestBuilder
from perf_benchmark.datasets.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import (
    DatasetPipeline,
    DatasetPrepareConfig,
    DatasetStorageLimitError,
)
from perf_benchmark.datasets.readers import JsonlReader


class CountingNormalizer(OpenAIMessagesNormalizer):
    def __init__(self) -> None:
        self.calls = 0

    def normalize(self, raw):
        self.calls += 1
        return super().normalize(raw)


def _source(path: Path, content: str = "hello") -> Path:
    path.write_text(
        '{"id":"one","messages":[{"role":"user","content":'
        f'"{content}"' + "}]}\n",
        encoding="utf-8",
    )
    return path


def _pipeline(normalizer=None) -> DatasetPipeline:
    return DatasetPipeline(
        JsonlReader(),
        normalizer or OpenAIMessagesNormalizer(),
        IndependentRequestBuilder(),
    )


def test_expired_prepared_cache_is_rebuilt(tmp_path: Path) -> None:
    source = _source(tmp_path / "source.jsonl")
    normalizer = CountingNormalizer()
    config = DatasetPrepareConfig(work_dir=tmp_path / "work", cache_ttl_hours=1)
    pipeline = _pipeline(normalizer)
    first = pipeline.prepare(source, config)
    expired = time.time() - 2 * 60 * 60
    os.utime(first.store_uri, (expired, expired))

    second = pipeline.prepare(source, config)

    assert first.snapshot_id == second.snapshot_id
    assert normalizer.calls == 2
    assert Path(second.store_uri).stat().st_mtime > expired


def test_cache_hit_updates_lru_timestamp_without_rebuilding(tmp_path: Path) -> None:
    source = _source(tmp_path / "source.jsonl")
    normalizer = CountingNormalizer()
    config = DatasetPrepareConfig(work_dir=tmp_path / "work", cache_ttl_hours=24)
    pipeline = _pipeline(normalizer)
    first = pipeline.prepare(source, config)
    old = time.time() - 60
    os.utime(first.store_uri, (old, old))

    second = pipeline.prepare(source, config)

    assert normalizer.calls == 1
    assert Path(second.store_uri).stat().st_mtime > old


def test_lru_prunes_old_prepared_files_to_work_db_budget(tmp_path: Path) -> None:
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    old_cache = work_dir / "prepared-old.db"
    old_cache.write_bytes(b"x" * 128_000)
    old = time.time() - 60
    os.utime(old_cache, (old, old))
    source = _source(tmp_path / "source.jsonl")

    prepared = _pipeline().prepare(
        source,
        DatasetPrepareConfig(
            work_dir=work_dir,
            max_work_db_bytes=100_000,
        ),
    )

    assert Path(prepared.store_uri).exists()
    assert not old_cache.exists()


def test_build_over_disk_budget_cleans_partial_databases(tmp_path: Path) -> None:
    source = _source(tmp_path / "source.jsonl", content="x" * 10_000)
    work_dir = tmp_path / "work"

    with pytest.raises(DatasetStorageLimitError, match="max_work_db_bytes"):
        _pipeline().prepare(
            source,
            DatasetPrepareConfig(work_dir=work_dir, max_work_db_bytes=1024),
        )

    assert list(work_dir.glob(".staging-*.db")) == []
    assert list(work_dir.glob(".prepared-building-*.db")) == []
    assert list(work_dir.glob("prepared-*.db")) == []


def test_dataset_config_exposes_cache_lifecycle_limits(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=tmp_path / "source.jsonl",
        work_dir=tmp_path / "work",
        cache_ttl_hours=12,
        max_work_db_bytes=1_000_000,
    )

    assert config.cache_ttl_hours == 12
    assert config.max_work_db_bytes == 1_000_000
