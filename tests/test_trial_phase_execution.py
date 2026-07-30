from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.application.components import ComponentGraph, build_component_graph
from perf_benchmark.application.phase_execution import (
    PhaseIntent,
    TrialPhaseExecutor,
)
from perf_benchmark.application.subscribers import SubscriberDefinition
from perf_benchmark.application.sweep import TrialPlan
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    OutputConfig,
    TargetConfig,
    WarmupConfig,
)
from perf_benchmark.core.events import RequestCompleted, RunPhase, TrialCompleted
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import (
    ConversationTraceBuilder,
    IndependentRequestBuilder,
)
from perf_benchmark.datasets.pipeline.sampling import SamplingConfig, SamplingService
from perf_benchmark.results.ingestion import (
    PersistedFactIngestion,
    ResultPersistenceError,
)
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.session_warmup import FirstTurnStateStore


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
            generated_text=f"answer:{spec.input.messages[-1].content}",
        )


class BlockingProtocolClient(InMemoryProtocolClient):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    async def execute(self, spec, _observer):
        self.requests.append(spec)
        self.started.set()
        await asyncio.Event().wait()


class WarmThenBlockingProtocolClient(InMemoryProtocolClient):
    def __init__(self, warmup_requests: int) -> None:
        super().__init__()
        self.warmup_requests = warmup_requests
        self.blocked = asyncio.Event()

    async def execute(self, spec, observer):
        if len(self.requests) < self.warmup_requests:
            return await super().execute(spec, observer)
        self.requests.append(spec)
        self.blocked.set()
        await asyncio.Event().wait()


class FailingCloseStateStore(FirstTurnStateStore):
    def close(self) -> None:
        super().close()
        raise RuntimeError("warm state cleanup failed")


class SecretFailingCloseStateStore(FirstTurnStateStore):
    def close(self) -> None:
        super().close()
        raise RuntimeError("opaque-credential")


class WarmupFailureProtocolClient(InMemoryProtocolClient):
    async def execute(self, spec, _observer):
        return replace(
            await super().execute(spec, _observer),
            outcome=RequestOutcome.CLIENT_ERROR,
            error_message="first turn failed",
        )


class FailingFactWriteDatabase:
    def __init__(
        self, database: ResultDatabase, *, fail_on_connect: int | tuple[int, ...]
    ) -> None:
        self.database, self.fail_on_connect, self.connects = database, fail_on_connect, 0

    def connect(self):
        self.connects += 1
        failures = (
            (self.fail_on_connect,)
            if isinstance(self.fail_on_connect, int)
            else self.fail_on_connect
        )
        if self.connects in failures:
            message = (
                "fact writer unavailable"
                if self.connects == failures[0]
                else "failure status unavailable"
            )
            raise sqlite3.OperationalError(message)
        return self.database.connect()


class ThreadCheckingDatabase:
    def __init__(self, database: ResultDatabase) -> None:
        self.database = database
        self.event_loop_thread = threading.get_ident()
        self.enforce_worker_thread = False
        self.connection_threads: list[int] = []

    def connect(self):
        current = threading.get_ident()
        self.connection_threads.append(current)
        if self.enforce_worker_thread:
            assert current != self.event_loop_thread
        return self.database.connect()


def _selection(
    tmp_path: Path,
    write_jsonl,
    count: int,
    *,
    content_bytes: int = 0,
    conversations: bool = False,
):
    source = write_jsonl(
        "phase-requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "conversation_id": "conversation" if conversations else None,
                "created": index,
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
        JsonlReader(),
        OpenAIMessagesNormalizer(),
        ConversationTraceBuilder() if conversations else IndependentRequestBuilder(),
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
    workload=None,
    prefetch_mb: int = 64,
    event_subscribers: tuple[PluginBinding, ...] = (),
    fail_on_connect: int | tuple[int, ...] | None = None,
    first_turn_state_factory=FirstTurnStateStore,
    api_key: str = "",
    database_adapter=None,
):
    result_db = tmp_path / "results.db"
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://unused", model="model", stream=False, api_key=api_key
        ),
        dataset=DatasetConfig(
            path=source,
            work_dir=tmp_path / "work",
            prefetch_mb=prefetch_mb,
        ),
        workload=workload or FixedConcurrencyConfig(concurrency=1),
        warmup=warmup,
        output=OutputConfig(result_db=result_db, console=False),
    )
    database = ResultDatabase(result_db)
    config.dataset.work_dir.mkdir(parents=True, exist_ok=True)
    storage = (
        FailingFactWriteDatabase(database, fail_on_connect=fail_on_connect)
        if fail_on_connect is not None
        else database_adapter(database)
        if database_adapter is not None
        else database
    )
    ingestion = PersistedFactIngestion(
        storage,
        batch_size=1,
        secret_values=(api_key,) if api_key else (),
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
            first_turn_state_factory=first_turn_state_factory,
        ),
        result_db,
    )


def _failing_terminal_subscriber() -> PluginBinding:
    def factory(_reducer, _ingestion, _state):
        def fail_completed(event) -> None:
            if event.phase is RunPhase.STEADY and isinstance(event.payload, RequestCompleted):
                raise RuntimeError("critical terminal subscriber failed")

        return fail_completed

    return PluginBinding(
        "event-subscriber",
        "failing-terminal",
        "1",
        criticality="critical",
        factory=SubscriberDefinition("synchronous", "critical", factory),
    )


def _failing_trial_completed_subscriber() -> PluginBinding:
    def factory(_reducer, _ingestion, _state):
        def fail_completed(event) -> None:
            if isinstance(event.payload, TrialCompleted):
                raise RuntimeError("trial completion subscriber failed")

        return fail_completed

    return PluginBinding(
        "event-subscriber",
        "failing-trial-completed",
        "1",
        criticality="critical",
        factory=SubscriberDefinition("synchronous", "critical", factory),
    )


def test_phase_intent_rejects_non_execution_discriminators() -> None:
    with pytest.raises(TypeError, match="invalid execution/workload phase intent"):
        PhaseIntent("measured", FixedConcurrencyConfig(concurrency=1), 1)


@pytest.mark.asyncio
async def test_measured_trial_executes_and_projects_through_one_phase_seam(
    tmp_path: Path, write_jsonl
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2)
    client = InMemoryProtocolClient()
    executor, result_db = _executor(tmp_path, source, client)
    result = await executor.execute(
        TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 2), selection
    )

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
        TrialPlan("trial", FixedConcurrencyConfig(concurrency=2), 0, 3), selection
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
async def test_first_turn_intent_seeds_measured_context_and_isolates_warmup_facts(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source = write_jsonl(
        "phase-requests.jsonl",
        [
            {
                "id": f"{conversation}-{turn}",
                "conversation_id": conversation,
                "created": turn,
                "messages": [
                    {"role": "user", "content": f"question-{conversation}-{turn}"}
                ],
            }
            for conversation in ("a", "b")
            for turn in range(2)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), ConversationTraceBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared"))
    selection = SamplingService(tmp_path / "selections").apply(
        prepared,
        SamplingConfig(selector="all", orderer="preserve"),
        run_id="phase-run",
    )
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=2,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    client = InMemoryProtocolClient()
    executor, result_db = _executor(tmp_path, source, client, workload=workload)

    result = await executor.execute(TrialPlan("trial", workload, 0, 2), selection)

    assert [len(request.input.messages) for request in client.requests] == [1, 1, 3, 3]
    assert all(
        request.input.messages[1].content
        == f"answer:{request.input.messages[0].content}"
        for request in client.requests[2:]
    )
    assert result.summary.total == result.summary.succeeded == 2
    assert result.summary.sessions_started == result.summary.sessions_completed == 2
    feed_resource_tracker.assert_released_once(2)
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 2
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
    scheduling = manifest["scheduling"]["trial"]
    assert [item["kind"] for item in scheduling["warmup"]] == ["first-turn"]
    assert scheduling["warmup"][0]["scheduling_policy_hash"] != scheduling["measured"][
        "scheduling_policy_hash"
    ]
    assert not list((tmp_path / "work").glob("first-turn-*.db*"))


@pytest.mark.asyncio
async def test_first_turn_failure_skips_measured_phase_and_closes_owned_resources(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2, conversations=True)
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    client = WarmupFailureProtocolClient()
    executor, result_db = _executor(tmp_path, source, client, workload=workload)

    with pytest.raises(RuntimeError, match="first-turn session warmup failed"):
        await executor.execute(TrialPlan("trial", workload, 0, 1), selection)

    assert len(client.requests) == 1
    feed_resource_tracker.assert_released_once(1)
    assert not list((tmp_path / "work").glob("first-turn-*.db*"))
    with sqlite3.connect(result_db) as connection:
        status, error, fact_count = connection.execute(
            "SELECT status, error, "
            "(SELECT COUNT(*) FROM request_results) FROM trials"
        ).fetchone()
    assert status == "failed"
    assert "first-turn session warmup failed" in error
    assert fact_count == 0


@pytest.mark.asyncio
async def test_cleanup_failure_is_persisted_as_diagnostic_without_failing_trial(
    tmp_path: Path, write_jsonl
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2, conversations=True)
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    executor, result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        workload=workload,
        first_turn_state_factory=FailingCloseStateStore,
    )

    result = await executor.execute(TrialPlan("trial", workload, 0, 1), selection)

    assert result.summary.succeeded == 1
    with sqlite3.connect(result_db) as connection:
        status, diagnostics = connection.execute(
            "SELECT status, diagnostics_json FROM trials"
        ).fetchone()
    assert status == "completed"
    assert json.loads(diagnostics)["phase_cleanup_failures"] == [
        "first-turn state cleanup failed: RuntimeError: warm state cleanup failed"
    ]
    assert not list((tmp_path / "work").glob("first-turn-*.db*"))


@pytest.mark.asyncio
async def test_phase_sqlite_work_runs_outside_the_event_loop_thread(
    tmp_path: Path, write_jsonl
) -> None:
    adapters = []

    def adapt(database: ResultDatabase) -> ThreadCheckingDatabase:
        adapter = ThreadCheckingDatabase(database)
        adapters.append(adapter)
        return adapter

    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, _result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        database_adapter=adapt,
    )
    adapters[0].enforce_worker_thread = True

    result = await executor.execute(
        TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
    )

    assert result.summary.succeeded == 1
    assert adapters[0].connection_threads


@pytest.mark.asyncio
async def test_cleanup_diagnostics_redact_configured_secret_values(
    tmp_path: Path, write_jsonl
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2, conversations=True)
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    executor, result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        workload=workload,
        first_turn_state_factory=SecretFailingCloseStateStore,
        api_key="opaque-credential",
    )

    await executor.execute(TrialPlan("trial", workload, 0, 1), selection)

    with sqlite3.connect(result_db) as connection:
        diagnostics = json.loads(
            connection.execute("SELECT diagnostics_json FROM trials").fetchone()[0]
        )
    assert diagnostics["phase_cleanup_failures"] == [
        "first-turn state cleanup failed: RuntimeError: **********"
    ]


@pytest.mark.asyncio
async def test_earliest_execution_failure_survives_later_cleanup_failure(
    tmp_path: Path, write_jsonl
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2, conversations=True)
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    executor, result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        workload=workload,
        event_subscribers=(_failing_terminal_subscriber(),),
        first_turn_state_factory=FailingCloseStateStore,
    )

    with pytest.raises(RuntimeError, match="critical terminal subscriber failed") as captured:
        await executor.execute(TrialPlan("trial", workload, 0, 1), selection)

    assert any(
        "first-turn state cleanup failed" in note
        for note in getattr(captured.value, "__notes__", ())
    )
    with sqlite3.connect(result_db) as connection:
        status, error, diagnostics = connection.execute(
            "SELECT status, error, diagnostics_json FROM trials"
        ).fetchone()
    assert (status, error) == ("failed", "critical terminal subscriber failed")
    assert "first-turn state cleanup failed" in diagnostics


@pytest.mark.asyncio
async def test_persistence_failure_precedes_execution_and_cleanup_failures(
    tmp_path: Path, write_jsonl
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2, conversations=True)
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    executor, result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        workload=workload,
        event_subscribers=(_failing_terminal_subscriber(),),
        fail_on_connect=5,
        first_turn_state_factory=FailingCloseStateStore,
    )

    with pytest.raises(ResultPersistenceError, match="fact writer unavailable") as captured:
        await executor.execute(TrialPlan("trial", workload, 0, 1), selection)

    assert any(
        "first-turn state cleanup failed" in note
        for note in getattr(captured.value, "__notes__", ())
    )
    with sqlite3.connect(result_db) as connection:
        status, error, diagnostics = connection.execute(
            "SELECT status, error, diagnostics_json FROM trials"
        ).fetchone()
    assert (status, error) == ("incomplete_persistence", "fact writer unavailable")
    assert "first-turn state cleanup failed" in diagnostics


@pytest.mark.asyncio
async def test_cancellation_after_first_turn_handoff_closes_all_owned_resources(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2, conversations=True)
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    client = WarmThenBlockingProtocolClient(1)
    executor, result_db = _executor(tmp_path, source, client, workload=workload)
    task = asyncio.create_task(
        executor.execute(TrialPlan("trial", workload, 0, 1), selection)
    )
    await asyncio.wait_for(client.blocked.wait(), timeout=2)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    feed_resource_tracker.assert_released_once(2)
    assert not list((tmp_path / "work").glob("first-turn-*.db*"))
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "failed"


@pytest.mark.asyncio
async def test_cancellation_closes_phase_owned_feed_and_fact_ingestion(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    client = BlockingProtocolClient()
    executor, result_db = _executor(tmp_path, source, client)
    task = asyncio.create_task(
        executor.execute(
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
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
async def test_cancellation_waits_for_trial_projection_before_marking_failed(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, result_db = _executor(tmp_path, source, InMemoryProtocolClient())
    projection_started, release_projection = threading.Event(), threading.Event()
    project = executor.projection.project

    def blocking_projection(*args, **kwargs):
        projection_started.set()
        assert release_projection.wait(timeout=2)
        return project(*args, **kwargs)

    monkeypatch.setattr(executor.projection, "project", blocking_projection)
    task = asyncio.create_task(
        executor.execute(
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
        )
    )
    assert await asyncio.to_thread(projection_started.wait, 2)

    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    release_projection.set()
    with pytest.raises(asyncio.CancelledError):
        await task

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
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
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
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
        )

    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials"
        ).fetchone()
    assert status == "failed"
    assert error == "critical terminal subscriber failed"


@pytest.mark.asyncio
async def test_trial_completed_publisher_failure_remains_an_execution_failure(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        event_subscribers=(_failing_trial_completed_subscriber(),),
    )

    with pytest.raises(RuntimeError, match="trial completion subscriber failed"):
        await executor.execute(
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
        )

    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials"
        ).fetchone()
    assert (status, error) == ("failed", "trial completion subscriber failed")


@pytest.mark.asyncio
async def test_late_publisher_failure_merges_cleanup_and_projection_diagnostics(
    tmp_path: Path, write_jsonl
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 2, conversations=True)
    workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(),
        warmup_first_turn=True,
    )
    executor, result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        workload=workload,
        event_subscribers=(_failing_trial_completed_subscriber(),),
        first_turn_state_factory=FailingCloseStateStore,
    )

    with pytest.raises(RuntimeError, match="trial completion subscriber failed"):
        await executor.execute(TrialPlan("trial", workload, 0, 1), selection)

    with sqlite3.connect(result_db) as connection:
        status, diagnostics_json = connection.execute(
            "SELECT status, diagnostics_json FROM trials"
        ).fetchone()
    diagnostics = json.loads(diagnostics_json)
    assert status == "failed"
    assert "online_metrics" in diagnostics
    assert diagnostics["phase_cleanup_failures"] == [
        "first-turn state cleanup failed: RuntimeError: warm state cleanup failed"
    ]


@pytest.mark.asyncio
async def test_feed_cleanup_cancellation_cancels_trial(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed

    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, result_db = _executor(tmp_path, source, InMemoryProtocolClient())
    close = SqliteWorkloadFeed.close

    async def cancel_after_close(feed) -> None:
        await close(feed)
        raise asyncio.CancelledError

    monkeypatch.setattr(SqliteWorkloadFeed, "close", cancel_after_close)
    with pytest.raises(asyncio.CancelledError):
        await executor.execute(
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
        )

    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "failed"


@pytest.mark.asyncio
async def test_persistence_failure_closes_feed_and_marks_incomplete_persistence(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, result_db = _executor(
        tmp_path, source, InMemoryProtocolClient(), fail_on_connect=4
    )

    with pytest.raises(ResultPersistenceError, match="fact writer unavailable"):
        await executor.execute(
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
        )

    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials"
        ).fetchone()
    assert status == "incomplete_persistence"
    assert error == "fact writer unavailable"


@pytest.mark.asyncio
async def test_earliest_persistence_failure_survives_failure_status_write_error(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source, selection = _selection(tmp_path, write_jsonl, 1)
    executor, _result_db = _executor(
        tmp_path,
        source,
        InMemoryProtocolClient(),
        fail_on_connect=(4, 5),
    )

    with pytest.raises(ResultPersistenceError, match="fact writer unavailable"):
        await executor.execute(
            TrialPlan("trial", FixedConcurrencyConfig(concurrency=1), 0, 1), selection
        )

    feed_resource_tracker.assert_released_once(1)
