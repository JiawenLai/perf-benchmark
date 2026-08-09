from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from perf_benchmark.application import TrialApplicationResult, run_benchmark
from perf_benchmark.application.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.datasets.preparation.executions import (
    PreparationCancelled,
    PreparationExecutionStatus,
    PreparationExecutionStore,
    PreparationFailed,
)
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.core.errors import LifecycleCleanupError
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.pipeline import (
    DatasetPipeline,
    DatasetPrepareConfig,
    DatasetStorageLimitError,
)
from perf_benchmark.datasets.io.readers import JsonlReader


class CountingNormalizer(OpenAIMessagesNormalizer):
    def __init__(self) -> None:
        self.calls = 0

    def normalize(self, raw):
        self.calls += 1
        return super().normalize(raw)


def _source(path: Path, content: str = "hello") -> Path:
    path.write_text(
        f'{{"id":"one","token_name":"user-1","created":"2026-08-07T00:00:00Z",'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},"messages":'
        f'[{{"role":"user","content":"{content}"' + "}]}\n",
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


def test_insufficient_free_space_fails_before_creating_partial_databases(
    tmp_path: Path, monkeypatch
) -> None:
    source = _source(tmp_path / "source.jsonl")
    work_dir = tmp_path / "work"
    monkeypatch.setattr(
        "perf_benchmark.datasets.pipeline.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=1023),
    )

    with pytest.raises(DatasetStorageLimitError, match="at least 1024 free bytes"):
        _pipeline().prepare(
            source,
            DatasetPrepareConfig(
                work_dir=work_dir,
                ingest_batch_bytes=4096,
                max_work_db_bytes=1024,
            ),
        )

    assert list(work_dir.glob("*.db*")) == []


def test_disk_full_during_ingest_cleans_every_partial_database(tmp_path: Path, monkeypatch) -> None:
    source = _source(tmp_path / "source.jsonl")
    work_dir = tmp_path / "work"

    def disk_full(*_args, **_kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(
        IndependentRequestBuilder,
        "append_normalized_batch",
        lambda *_args, **_kwargs: disk_full(),
    )

    with pytest.raises(sqlite3.OperationalError, match="disk is full"):
        _pipeline().prepare(
            source,
            DatasetPrepareConfig(work_dir=work_dir, ingest_batch_rows=1),
        )

    assert list(work_dir.glob(".staging-*.db*")) == []
    assert list(work_dir.glob(".prepared-building-*.db*")) == []
    assert list(work_dir.glob("prepared-*.db*")) == []


def test_dataset_config_exposes_cache_lifecycle_limits(tmp_path: Path) -> None:
    config = DatasetConfig(
        path=tmp_path / "source.jsonl",
        profile="openai-messages",
        work_dir=tmp_path / "work",
        cache_ttl_hours=12,
        max_work_db_bytes=1_000_000,
    )

    assert config.cache_ttl_hours == 12
    assert config.max_work_db_bytes == 1_000_000


@pytest.mark.asyncio
async def test_run_scoped_prepared_database_is_removed_after_run(
    tmp_path: Path, monkeypatch
) -> None:
    source = _source(tmp_path / "source.jsonl")
    work_dir = tmp_path / "work"

    class FakeClient:
        async def close(self) -> None:
            pass

    async def fake_trial(_self, plan, _selection):
        return TrialApplicationResult(plan.trial_id, None)

    async def preflight(*_args, **_kwargs):
        return "m"

    monkeypatch.setattr("perf_benchmark.application.preflight_model", preflight)
    monkeypatch.setattr(
        "perf_benchmark.application.load_executor.build_protocol_client",
        lambda *a, **k: FakeClient(),
    )
    monkeypatch.setattr(
        "perf_benchmark.application.phase_execution.TrialPhaseExecutor.execute",
        fake_trial,
    )

    result = await run_benchmark(
        EffectiveConfig(
            target=TargetConfig(base_url="http://localhost", model="m"),
            dataset=DatasetConfig(
                path=source,
                profile="openai-messages",
                work_dir=work_dir,
                cache_policy="run-scoped",
            ),
            trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
            warmup={"kind": "disabled"},
            results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
        )
    )

    assert result.preparation_execution is not None
    assert result.preparation_execution.execution_id
    assert list(work_dir.glob("prepared-*.db")) == []


@pytest.mark.asyncio
async def test_run_scoped_prepared_database_is_removed_after_preflight_failure(
    tmp_path: Path, monkeypatch
) -> None:
    source = _source(tmp_path / "failure.jsonl")
    work_dir = tmp_path / "work"

    async def preflight(*_args, **_kwargs):
        raise RuntimeError("preflight failed")

    monkeypatch.setattr("perf_benchmark.application.preflight_model", preflight)

    with pytest.raises(PreparationFailed, match="workload preparation failed") as caught:
        await run_benchmark(_run_scoped_config(tmp_path, source, work_dir))

    assert caught.value.__cause__ is None
    failed = PreparationExecutionStore(work_dir / "preparation-executions.db").all()[0]
    assert failed.error_type == "RuntimeError"
    assert list(work_dir.glob("prepared-*.db")) == []


@pytest.mark.asyncio
async def test_run_scoped_prepared_database_is_removed_after_cancellation(
    tmp_path: Path, monkeypatch
) -> None:
    source = _source(tmp_path / "cancel.jsonl")
    work_dir = tmp_path / "work"
    started = asyncio.Event()

    async def preflight(*_args, **_kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("perf_benchmark.application.preflight_model", preflight)
    task = asyncio.create_task(run_benchmark(_run_scoped_config(tmp_path, source, work_dir)))
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert list(work_dir.glob("prepared-*.db")) == []
    executions = PreparationExecutionStore(work_dir / "preparation-executions.db").all()
    assert len(executions) == 1
    assert executions[0].status is PreparationExecutionStatus.CANCELLED


@pytest.mark.asyncio
async def test_cleanup_cancellation_does_not_replace_preparation_cancellation(
    tmp_path: Path, monkeypatch
) -> None:
    source = _source(tmp_path / "cancel-cleanup.jsonl")
    work_dir = tmp_path / "work"
    started = asyncio.Event()
    acquire = PreparedDatasetScope.acquire

    def acquire_with_cancelled_cleanup(*args, **kwargs):
        acquired = acquire(*args, **kwargs)

        def cleanup() -> None:
            acquired.release()
            raise asyncio.CancelledError("credential=private")

        return PreparedDatasetScope(acquired.prepared, cleanup)

    async def preflight(*_args, **_kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(PreparedDatasetScope, "acquire", acquire_with_cancelled_cleanup)
    monkeypatch.setattr("perf_benchmark.application.preflight_model", preflight)
    task = asyncio.create_task(run_benchmark(_run_scoped_config(tmp_path, source, work_dir)))
    await started.wait()
    task.cancel()

    with pytest.raises(PreparationCancelled) as caught:
        await task

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    execution = PreparationExecutionStore(work_dir / "preparation-executions.db").all()[0]
    assert execution.status is PreparationExecutionStatus.CANCELLED
    assert execution.cleanup_errors == (
        {
            "error_type": "CancelledError",
            "summary": "CancelledError (details redacted)",
        },
    )
    assert b"private" not in (work_dir / "preparation-executions.db").read_bytes()


@pytest.mark.asyncio
async def test_preparation_cleanup_failure_is_recorded_without_changing_success(
    tmp_path: Path, monkeypatch
) -> None:
    source = _source(tmp_path / "cleanup.jsonl")
    work_dir = tmp_path / "work"
    acquire = PreparedDatasetScope.acquire

    def acquire_with_failing_cleanup(*args, **kwargs):
        acquired = acquire(*args, **kwargs)

        def cleanup() -> None:
            acquired.release()
            raise RuntimeError("credential=private")

        return PreparedDatasetScope(acquired.prepared, cleanup)

    class FakeClient:
        async def close(self) -> None:
            pass

    async def fake_trial(_self, plan, _selection):
        return TrialApplicationResult(plan.trial_id, None)

    async def preflight(*_args, **_kwargs):
        return "m"

    monkeypatch.setattr(PreparedDatasetScope, "acquire", acquire_with_failing_cleanup)
    monkeypatch.setattr("perf_benchmark.application.preflight_model", preflight)
    monkeypatch.setattr(
        "perf_benchmark.application.load_executor.build_protocol_client",
        lambda *a, **k: FakeClient(),
    )
    monkeypatch.setattr(
        "perf_benchmark.application.phase_execution.TrialPhaseExecutor.execute",
        fake_trial,
    )

    with pytest.raises(LifecycleCleanupError) as caught:
        await run_benchmark(_run_scoped_config(tmp_path, source, work_dir))

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    journal = PreparationExecutionStore(work_dir / "preparation-executions.db")
    completed = journal.all()[0]
    assert completed.status is PreparationExecutionStatus.SUCCEEDED
    assert completed.cleanup_errors == (
        {
            "error_type": "LifecycleCleanupError",
            "summary": "LifecycleCleanupError (details redacted)",
        },
    )
    assert b"credential=private" not in journal.path.read_bytes()


def _run_scoped_config(tmp_path: Path, source: Path, work_dir: Path) -> EffectiveConfig:
    return EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            profile="openai-messages",
            work_dir=work_dir,
            cache_policy="run-scoped",
        ),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        warmup={"kind": "disabled"},
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )
