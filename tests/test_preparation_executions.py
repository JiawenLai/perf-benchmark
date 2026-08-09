from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager

import pytest
from aiohttp import web

from perf_benchmark.application import run_benchmark
from perf_benchmark.datasets.preparation.executions import (
    PreparationArtifactKind,
    PreparationArtifactIdentity,
    PreparationCancelled,
    PreparationFailed,
    PreparationExecutionStatus,
    PreparationExecutionStore,
    PreparationSuccessRef,
)
from perf_benchmark.config import (
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    ClosedLoopTrialsConfig,
    ResultsConfig,
    TargetConfig,
)
from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.core.errors import DatasetPreparationError


@asynccontextmanager
async def _target_server():
    async def respond(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        )

    application = web.Application()
    application.router.add_post("/v1/chat/completions", respond)
    runner = web.AppRunner(application)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


def test_preparation_execution_publishes_one_immutable_success_reference(tmp_path):
    database = tmp_path / "preparation-executions.db"
    store = PreparationExecutionStore(database)

    running = store.begin()

    assert running.status is PreparationExecutionStatus.RUNNING
    assert PreparationExecutionStore(database).get(running.execution_id) == running

    artifact = PreparationArtifactIdentity(PreparationArtifactKind.PREPARED_DATASET, "dataset-7")
    success = store.succeed(running.execution_id, artifacts=(artifact,))

    assert success == PreparationSuccessRef(running.execution_id, (artifact,))
    completed = PreparationExecutionStore(database).get(running.execution_id)
    assert completed.status is PreparationExecutionStatus.SUCCEEDED
    assert completed.artifacts == (artifact,)
    assert completed.completed_at is not None


def test_preparation_execution_rejects_an_incompatible_existing_schema(tmp_path):
    database = tmp_path / "preparation-executions.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE preparation_executions (execution_id TEXT PRIMARY KEY)"
        )

    with pytest.raises(RuntimeError, match="incompatible preparation execution database"):
        PreparationExecutionStore(database)


def test_preparation_failure_retains_only_sanitized_diagnostics(tmp_path):
    database = tmp_path / "preparation-executions.db"
    store = PreparationExecutionStore(database)
    running = store.begin()
    source_error = DatasetPreparationError(
        "prompt=private credential=secret Authorization=Bearer-token",
        code="invalid_source_record",
        stage="normalization",
        context={"response_body": "private response", "media": b"private media"},
    )

    failure = store.fail(running.execution_id, source_error)

    assert isinstance(failure, PreparationFailed)
    assert failure.__cause__ is None
    assert failure.preparation_execution_id == running.execution_id
    assert failure.diagnostic_ref == f"preparation-execution:{running.execution_id}"
    assert failure.stage == "normalization"
    failed = PreparationExecutionStore(database).get(running.execution_id)
    assert failed.status is PreparationExecutionStatus.FAILED
    assert failed.error_type == "DatasetPreparationError"
    assert failed.error_code == "invalid_source_record"
    assert failed.error_stage == "normalization"
    assert failed.error_summary == "DatasetPreparationError (details redacted)"
    assert failed.profile_identity is None
    assert failed.diagnostic_ref == failure.diagnostic_ref
    assert failed.artifacts == ()
    persisted = database.read_bytes()
    for secret in (b"private", b"secret", b"Authorization", b"Bearer-token"):
        assert secret not in persisted


def test_preparation_cancellation_and_cleanup_failure_keep_primary_outcome(tmp_path):
    database = tmp_path / "preparation-executions.db"
    store = PreparationExecutionStore(database)
    running = store.begin()
    cancellation = asyncio.CancelledError("prompt=private")

    primary = store.fail(running.execution_id, cancellation)
    store.record_cleanup_failure(
        running.execution_id,
        RuntimeError("credential=secret"),
        primary_error=primary,
    )

    assert isinstance(primary, PreparationCancelled)
    assert primary.preparation_execution_id == running.execution_id
    assert primary.__cause__ is None
    cancelled = PreparationExecutionStore(database).get(running.execution_id)
    assert cancelled.status is PreparationExecutionStatus.CANCELLED
    assert cancelled.error_code == "preparation_cancelled"
    assert cancelled.cleanup_errors == (
        {
            "error_type": "RuntimeError",
            "summary": "RuntimeError (details redacted)",
        },
    )
    assert database.read_bytes().find(b"private") == -1
    assert database.read_bytes().find(b"secret") == -1


@pytest.mark.asyncio
async def test_application_persists_preparation_failure_before_run_creation(tmp_path):
    work_dir = tmp_path / "work"
    result_database = tmp_path / "results.db"
    config = EffectiveConfig.model_construct(
        target=TargetConfig(
            base_url="http://127.0.0.1:1",
            model="model-a",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(
            path=tmp_path / "prompt-private-missing.jsonl",
            profile="openai-messages",
            work_dir=work_dir,
        ),
        selection=SelectionConfigModel(),
        trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
        results=ResultsConfig(database=result_database, reporters=()),
    )

    with pytest.raises(PreparationFailed) as caught:
        await run_benchmark(config)

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    journal = PreparationExecutionStore(work_dir / "preparation-executions.db")
    failed = journal.get(caught.value.preparation_execution_id)
    assert failed.status is PreparationExecutionStatus.FAILED
    assert failed.diagnostic_ref == caught.value.diagnostic_ref
    assert failed.artifacts == ()
    assert not result_database.exists()
    assert b"prompt-private" not in journal.path.read_bytes()


@pytest.mark.asyncio
async def test_later_stage_failure_does_not_change_successful_preparation(tmp_path):
    source = tmp_path / "requests.jsonl"
    source.write_text(
        json.dumps(
            {
                "id": "request-1",
                "token_name": "user-1",
                "created": "2026-08-07T00:00:00Z",
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "messages": [{"role": "user", "content": "hello"}],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    work_dir = tmp_path / "work"
    result_database = tmp_path / "results.db"
    with sqlite3.connect(result_database) as connection:
        connection.execute("CREATE TABLE incompatible (value TEXT)")

    async with _target_server() as base_url:
        config = EffectiveConfig.model_construct(
            target=TargetConfig(
                base_url=base_url,
                model="model-a",
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(
                path=source,
                profile="openai-messages",
                work_dir=work_dir,
            ),
            selection=SelectionConfigModel(),
            trials=ClosedLoopTrialsConfig(measured_candidates_count=1, concurrencies=1),
            warmup=DisabledWarmupPluginConfig(),
            results=ResultsConfig(database=result_database, reporters=()),
        )
        with pytest.raises(RuntimeError, match="incompatible result database"):
            await run_benchmark(config)

    executions = PreparationExecutionStore(work_dir / "preparation-executions.db").all()
    assert len(executions) == 1
    assert executions[0].status is PreparationExecutionStatus.SUCCEEDED
    assert {artifact.kind for artifact in executions[0].artifacts} == {
        PreparationArtifactKind.PREPARED_DATASET,
        PreparationArtifactKind.SELECTION,
    }
