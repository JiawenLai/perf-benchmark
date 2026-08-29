from __future__ import annotations

from support import configured_benchmark

from result_facts_support import run_facts

import asyncio
import json
import sqlite3

import pytest

from perf_benchmark.application.composition.assembly import build_plugin_graph
from perf_benchmark.application.preparation.dataset_lifecycle import PreparedDatasetScope
from perf_benchmark.application.preparation.dataset_preparation import (
    resolve_dataset_preparation_route,
)
from perf_benchmark.application.execution.phase_execution import TrialPhaseExecutor
from perf_benchmark.application.preparation.workload_preparer import ExecutionConfig
from perf_benchmark.application.preparation.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.application.preparation.trial_assembly import (
    TrialAssemblyService,
    resolve_warmup_config,
)
from perf_benchmark.config import (
    ClosedLoopTrialsConfig,
    DatasetConfig,
    DisabledWarmupPluginConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig
from perf_benchmark.results.ingestion import PersistedFactIngestion, ResultPersistenceError
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.datasets.preparation.media import MediaLimits
from perf_benchmark.plugins.host.contracts import FrozenModel


def _phase_case(tmp_path):
    source = tmp_path / "phase.jsonl"
    source.write_text(
        '{"id":"request","token_name":"test-user","created":"2026-08-07T10:00:00Z",'
        '"usage":{"prompt_tokens":1,"completion_tokens":1},'
        '"messages":[{"role":"user","content":"hello"}]}\n',
        encoding="utf-8",
    )
    workload = FixedConcurrencyConfig(concurrency=1)
    dataset = DatasetConfig(
        path=source,
        profile="openai-messages",
        work_dir=tmp_path / "work",
    )
    config = configured_benchmark(
        target=TargetConfig(base_url="http://unused", model="model"),
        dataset=dataset,
        trials=ClosedLoopTrialsConfig(concurrencies=1, measured_candidates_count=1),
        warmup=DisabledWarmupPluginConfig(),
        results=ResultsConfig(database=tmp_path / "results.db", reporters=()),
    )
    profile_binding = resolve_profile_binding(
        config.dataset.profile, config.dataset.profile_settings
    )
    plugin_graph = build_plugin_graph(
        config,
        profile_binding=profile_binding,
        input_kind=profile_binding.definition.capabilities.input_kinds[0],
    )
    plan = None
    selection = None
    with PreparedDatasetScope.acquire(
        dataset,
        workload,
        global_seed=config.chassis.seed,
        route=resolve_dataset_preparation_route(dataset, workload, profile_binding=profile_binding),
    ) as prepared:
        selection_service = SelectionAssemblyService(
            tmp_path / "selections", SelectionConfigModel(), media_limits=MediaLimits()
        )
        pool = selection_service.select(prepared, run_id="run")
        trial_service = TrialAssemblyService(
            selection=SelectionConfigModel(),
            workload=workload,
            trial_config=config.workload.trials,
            warmup_config=resolve_warmup_config(workload, config.workload.warmup),
        )
        plan = trial_service.allocate(pool, trial_service.describe(run_id="run")).trials[0]
        selection = selection_service.materialize(prepared, pool)
    assert plan is not None
    assert selection is not None
    database = ResultDatabase(tmp_path / "results.db")
    ingestion = PersistedFactIngestion(database, batch_size=1)
    ingestion.begin_run("run", effective_config={}, run_facts=run_facts())
    executor = TrialPhaseExecutor(
        run_id="run",
        config=ExecutionConfig(
            seed=config.chassis.seed,
            dataset=FrozenModel(config.dataset),
            target=FrozenModel(config.protocol.target),
            quality=FrozenModel(config.chassis.quality),
            fact_store=FrozenModel(config.chassis.fact_store),
        ),
        ingestion=ingestion,
        client=object(),  # type: ignore[arg-type]
        plugin_graph=plugin_graph,
        workload_compilation=config.workload.freeze(),
    )
    return executor, ingestion, plan, selection, database.path


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("execution_error", "close_error", "expected_type", "expected_message", "status"),
    (
        (
            RuntimeError("engine failed"),
            OSError("cleanup failed"),
            RuntimeError,
            "engine failed",
            "failed",
        ),
        (
            RuntimeError("engine failed"),
            ResultPersistenceError("writer failed"),
            ResultPersistenceError,
            "writer failed",
            "incomplete_persistence",
        ),
        (
            asyncio.CancelledError("cancelled"),
            OSError("cleanup failed"),
            asyncio.CancelledError,
            "cancelled",
            "failed",
        ),
        (
            RuntimeError("engine failed"),
            asyncio.CancelledError("cleanup cancelled"),
            RuntimeError,
            "engine failed",
            "failed",
        ),
    ),
)
async def test_trial_phase_failure_precedence_and_cleanup_diagnostics(
    tmp_path,
    monkeypatch,
    execution_error,
    close_error,
    expected_type,
    expected_message,
    status,
) -> None:
    executor, ingestion, plan, selection, database = _phase_case(tmp_path)
    close_calls = 0
    original_close = ingestion.close

    async def fail_phase(*_args, **_kwargs):
        raise execution_error

    async def close_then_fail():
        nonlocal close_calls
        close_calls += 1
        await original_close()
        raise close_error

    monkeypatch.setattr(executor, "_run_phase", fail_phase)
    monkeypatch.setattr(ingestion, "close", close_then_fail)

    with pytest.raises(expected_type, match=expected_message) as captured:
        await executor.execute(plan, selection)

    assert close_calls == 1
    with sqlite3.connect(database) as connection:
        actual_status, diagnostics_json = connection.execute(
            "SELECT status, diagnostics_json FROM trials"
        ).fetchone()
    assert actual_status == status
    diagnostics = json.loads(diagnostics_json or "{}")
    if isinstance(close_error, OSError):
        assert "cleanup failed" in diagnostics["phase_cleanup_failures"][0]
        assert "cleanup failed" in " ".join(getattr(captured.value, "__notes__", ()))
    else:
        assert "phase_cleanup_failures" not in diagnostics


@pytest.mark.asyncio
async def test_trial_phase_fail_trial_persistence_failure_overrides_execution_failure(
    tmp_path, monkeypatch
) -> None:
    executor, ingestion, plan, selection, _database = _phase_case(tmp_path)

    async def fail_phase(*_args, **_kwargs):
        raise RuntimeError("engine failed")

    def fail_trial(*_args, **_kwargs):
        raise sqlite3.OperationalError("failure status write failed")

    monkeypatch.setattr(executor, "_run_phase", fail_phase)
    monkeypatch.setattr(ingestion, "fail_trial", fail_trial)

    with pytest.raises(ResultPersistenceError, match="failure status write failed"):
        await executor.execute(plan, selection)


@pytest.mark.asyncio
async def test_trial_phase_publisher_failure_is_primary_and_closes_ingestion(
    tmp_path, monkeypatch
) -> None:
    executor, ingestion, plan, selection, database = _phase_case(tmp_path)
    close_calls = 0
    original_close = ingestion.close

    async def fail_publish(_event):
        raise RuntimeError("publisher failed")

    async def recording_close():
        nonlocal close_calls
        close_calls += 1
        await original_close()

    monkeypatch.setattr(ingestion, "ingest", fail_publish)
    monkeypatch.setattr(ingestion, "close", recording_close)

    with pytest.raises(RuntimeError, match="publisher failed"):
        await executor.execute(plan, selection)

    assert close_calls == 1
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT status, error FROM trials").fetchone() == (
            "failed",
            "publisher failed",
        )
