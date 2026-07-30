from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest

from perf_benchmark.application.components import ComponentGraph, build_component_graph
from perf_benchmark.application.phase_execution import (
    TrialPhaseExecution,
    TrialPhaseExecutor,
)
from perf_benchmark.application.subscribers import SubscriberDefinition
from perf_benchmark.application.sweep import TrialPlan
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    OutputConfig,
    TargetConfig,
    WarmupConfig,
)
from perf_benchmark.core.events import RequestCompleted
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.sampling import SamplingConfig, SamplingService
from perf_benchmark.results.ingestion import PersistedFactIngestion, ResultPersistenceError
from perf_benchmark.results.schema import ResultDatabase


class InMemoryProtocolClient:
    def __init__(self) -> None:
        self.requests = []

    async def execute(self, spec, _observer):
        self.requests.append(spec)
        await asyncio.sleep(0)
        return replace(
            RequestResult(
                spec=spec,
                outcome=RequestOutcome.SUCCESS,
                scheduled_offset_ns=1,
                started_offset_ns=2,
                first_output_offset_ns=3,
                completed_offset_ns=4,
            ),
            prompt_tokens=1,
            completion_tokens=2,
        )


class BlockingProtocolClient(InMemoryProtocolClient):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    async def execute(self, spec, _observer):
        self.requests.append(spec)
        self.started.set()
        await asyncio.Event().wait()


class FailingFactWriteDatabase:
    def __init__(self, database: ResultDatabase, *, fail_on_connect: int) -> None:
        self.database, self.fail_on_connect, self.connects = database, fail_on_connect, 0

    def connect(self):
        self.connects += 1
        if self.connects == self.fail_on_connect:
            raise sqlite3.OperationalError("fact writer unavailable")
        return self.database.connect()


def _selection(tmp_path: Path, write_jsonl, count: int, *, content_bytes: int = 0):
    source = write_jsonl(
        "phase-requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [
                    {
                        "role": "user",
                        "content": "x" * content_bytes if content_bytes else str(index),
                    }
                ],
            }
            for index in range(count)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared"))
    return source, SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="phase-run",
    )


def _executor(
    tmp_path: Path,
    source: Path,
    client: InMemoryProtocolClient,
    *,
    warmup: WarmupConfig | None = None,
    prefetch_mb: int = 64,
    event_subscribers: tuple[PluginBinding, ...] = (),
    fail_fact_write: bool = False,
):
    result_db = tmp_path / "results.db"
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://unused", model="model", stream=False),
        dataset=DatasetConfig(
            path=source,
            work_dir=tmp_path / "work",
            prefetch_mb=prefetch_mb,
        ),
        workload=FixedConcurrencyConfig(concurrency=1),
        warmup=warmup,
        output=OutputConfig(result_db=result_db, console=False),
    )
    database = ResultDatabase(result_db)
    ingestion = PersistedFactIngestion(
        FailingFactWriteDatabase(database, fail_on_connect=4)
        if fail_fact_write
        else database,
        batch_size=1,
    )
    ingestion.begin_run("run", effective_config={}, manifest={"scheduling": {}})
    graph = build_component_graph(config)
    if event_subscribers:
        graph = ComponentGraph((*graph.bindings, *event_subscribers))
    return (
        TrialPhaseExecutor(
            run_id="run",
            config=config,
            ingestion=ingestion,
            client=client,
            component_graph=graph,
        ),
        result_db,
    )


def _failing_terminal_subscriber() -> PluginBinding:
    def factory(_reducer, _ingestion, _state):
        def fail_completed(event) -> None:
            if isinstance(event.payload, RequestCompleted):
                raise RuntimeError("critical terminal subscriber failed")

        return fail_completed

    return PluginBinding(
        "event-subscriber",
        "failing-terminal",
        "1",
        criticality="critical",
        factory=SubscriberDefinition("synchronous", "critical", factory),
    )


@pytest.mark.asyncio
async def test_measured_trial_executes_and_projects_through_one_phase_seam(
    tmp_path: Path, write_jsonl
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2)
    client = InMemoryProtocolClient()
    executor, result_db = _executor(tmp_path, source, client)
    execution = TrialPhaseExecution(
        TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 2),
        selection,
    )

    result = await executor.execute(execution)

    assert (result.summary.total, result.summary.succeeded, result.summary.failed) == (2, 2, 0)
    assert [request.source_request_id for request in client.requests] == [
        "request-0",
        "request-1",
    ]
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "completed"
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 2
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
    assert manifest["scheduling"]["trial"]["measured"]["scheduling_contract_version"] == "2"

    with pytest.raises(FrozenInstanceError):
        execution.plan = execution.plan


@pytest.mark.asyncio
async def test_request_warmup_and_measured_intents_share_one_execution_but_isolate_facts(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 3)
    client = InMemoryProtocolClient()
    executor, result_db = _executor(
        tmp_path,
        source,
        client,
        warmup=WarmupConfig(requests=2, concurrency=1, data_source="trial-prefix"),
    )

    result = await executor.execute(
        TrialPhaseExecution(
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=2), 0, 3),
            selection,
        )
    )

    assert [request.source_request_id for request in client.requests] == [
        "request-0",
        "request-1",
        "request-0",
        "request-1",
        "request-2",
    ]
    assert result.summary.total == result.summary.succeeded == 3
    feed_resource_tracker.assert_released_once(2)
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 3
        assert connection.execute("SELECT DISTINCT phase FROM request_results").fetchall() == [
            ("steady",)
        ]
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
    scheduling = manifest["scheduling"]["trial"]
    assert [item["kind"] for item in scheduling["warmup"]] == ["request"]
    assert scheduling["warmup"][0]["scheduling_policy_hash"] != scheduling["measured"][
        "scheduling_policy_hash"
    ]


@pytest.mark.asyncio
async def test_cancellation_closes_phase_owned_feed_and_fact_ingestion(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    client = BlockingProtocolClient()
    executor, result_db = _executor(tmp_path, source, client)
    task = asyncio.create_task(
        executor.execute(
            TrialPhaseExecution(
                TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1),
                selection,
            )
        )
    )
    await asyncio.wait_for(client.started.wait(), timeout=2)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "failed"


@pytest.mark.asyncio
async def test_engine_failure_closes_feed_and_persists_primary_error(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(
        tmp_path, write_jsonl, 1, content_bytes=2 * 1024 * 1024
    )
    executor, result_db = _executor(
        tmp_path, source, InMemoryProtocolClient(), prefetch_mb=1
    )

    with pytest.raises(MemoryError, match="prepared unit exceeds the prefetch bound"):
        await executor.execute(
            TrialPhaseExecution(
                TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1),
                selection,
            )
        )

    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials"
        ).fetchone()
    assert status == "failed"
    assert "prepared unit exceeds the prefetch bound" in error


@pytest.mark.asyncio
async def test_publisher_failure_closes_feed_and_persists_primary_error(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        event_subscribers=(_failing_terminal_subscriber(),),
    )

    with pytest.raises(RuntimeError, match="critical terminal subscriber failed"):
        await executor.execute(
            TrialPhaseExecution(
                TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1),
                selection,
            )
        )

    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials"
        ).fetchone()
    assert status == "failed"
    assert error == "critical terminal subscriber failed"


@pytest.mark.asyncio
async def test_persistence_failure_closes_feed_and_marks_incomplete_persistence(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, result_db = _executor(
        tmp_path, source, InMemoryProtocolClient(), fail_fact_write=True
    )

    with pytest.raises(ResultPersistenceError, match="fact writer unavailable"):
        await executor.execute(
            TrialPhaseExecution(
                TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1),
                selection,
            )
        )

    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials"
        ).fetchone()
    assert status == "incomplete_persistence"
    assert error == "fact writer unavailable"
