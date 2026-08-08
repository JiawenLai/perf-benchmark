from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.application.components import build_component_graph
from perf_benchmark.application.phase_execution import TrialPhaseExecutor
from perf_benchmark.application.selection_assembly import (
    configured_selection_assembly as SelectionAssemblyService,
)
from perf_benchmark.application.trial_assembly import (
    configured_trial_assembly as TrialAssemblyService,
)
from perf_benchmark.application.trial_assembly import (
    DisabledWarmupPluginConfig,
    FirstTurnWarmupPluginConfig,
    RequestCountWarmupPluginConfig,
    RequestRatioWarmupPluginConfig,
)
from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    SessionRequestRateConfig,
    TargetConfig,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.config.models import SelectionConfigModel
from perf_benchmark.datasets.adapters.openai_messages import OpenAIMessagesNormalizer
from perf_benchmark.datasets.io.readers import JsonlReader
from perf_benchmark.datasets.pipeline import DatasetPipeline, DatasetPrepareConfig
from perf_benchmark.datasets.pipeline.builders import IndependentRequestBuilder
from perf_benchmark.datasets.pipeline.builders import ConversationTraceBuilder
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.metric_points import load_trial_summary_from_metric_points
from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjector,
)
from perf_benchmark.results.schema import ResultDatabase


def _selection(tmp_path: Path, write_jsonl, count: int):
    source = write_jsonl(
        "single-run.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(count)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared"))
    return SelectionAssemblyService(tmp_path / "selections", SelectionConfigModel()).apply(
        prepared, run_id="run"
    )


def _session_selection(tmp_path: Path, write_jsonl, count: int):
    source = write_jsonl(
        "single-run-sessions.jsonl",
        [
            {
                "id": f"session-{index}-0",
                "conversation_id": f"session-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(count)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), ConversationTraceBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared-sessions"))
    return SelectionAssemblyService(tmp_path / "session-selections", SelectionConfigModel()).apply(
        prepared, run_id="run"
    )


def _project_trial(result_db: Path, trial_id: str):
    projection = ResultProjector(result_db.parent / "projections").project(
        PersistedRunFactsRef(result_db, "run"),
        ProjectionContract("trial-result-v1", FORMULA_VERSION, scope="trial"),
        trial_id=trial_id,
    )
    with sqlite3.connect(projection.location) as connection:
        return load_trial_summary_from_metric_points(connection, trial_id)


def test_omitted_trial_and_warmup_bind_default_plugins_and_partition_units(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 5)

    plan = TrialAssemblyService(
        selection=SelectionConfigModel(),
        workload=FixedConcurrencyConfig(concurrency=2),
    ).plan(selection, run_id="run")

    assert [binding.name for binding in plan.plugin_bindings] == [
        "single",
        "request-count",
    ]
    assert plan.plugin_bindings[0].config == {}
    assert dict(plan.plugin_bindings[1].config) == {"concurrency": 1, "count": 1}
    assert len(plan.trials) == 1
    trial = plan.trials[0]
    assert trial.trial_id == "run-trial-0001"
    assert trial.warmup.kind == "request-count"
    assert trial.warmup.concurrency == 1
    assert (trial.allocation.warmup.start, trial.allocation.warmup.count) == (0, 1)
    assert (trial.allocation.measured.start, trial.allocation.measured.count) == (1, 4)
    assert trial.allocation.warmup.stop <= trial.allocation.measured.start
    assert trial.allocation.warmup_ids_hash
    assert trial.allocation.measured_ids_hash
    assert plan.allocation.allocation_hash


def test_disabled_warmup_assigns_every_eligible_unit_to_measured(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 5)

    plan = TrialAssemblyService(
        selection=SelectionConfigModel(),
        workload=FixedConcurrencyConfig(concurrency=2),
        warmup=DisabledWarmupPluginConfig(),
    ).plan(selection, run_id="run")

    trial = plan.trials[0]
    assert plan.plugin_bindings[1].name == "disabled"
    assert trial.allocation.warmup.count == 0
    assert (trial.allocation.measured.start, trial.allocation.measured.count) == (0, 5)


def test_request_count_warmup_uses_an_exclusive_prefix(tmp_path: Path, write_jsonl) -> None:
    selection = _selection(tmp_path, write_jsonl, 7)

    plan = TrialAssemblyService(
        selection=SelectionConfigModel(measured_count=4),
        workload=FixedConcurrencyConfig(concurrency=2),
        warmup=RequestCountWarmupPluginConfig(count=2, concurrency=3),
    ).plan(selection, run_id="run")

    trial = plan.trials[0]
    assert (trial.warmup.count, trial.warmup.concurrency) == (2, 3)
    assert (trial.allocation.warmup.start, trial.allocation.warmup.count) == (0, 2)
    assert (trial.allocation.measured.start, trial.allocation.measured.count) == (2, 4)


def test_request_ratio_with_all_solves_the_confirmed_integer_budget(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 1000)

    plan = TrialAssemblyService(
        selection=SelectionConfigModel(),
        workload=FixedConcurrencyConfig(concurrency=2),
        warmup=RequestRatioWarmupPluginConfig(ratio=0.1, concurrency=8),
    ).plan(selection, run_id="run")

    trial = plan.trials[0]
    assert trial.allocation.warmup.count == 91
    assert trial.allocation.measured.count == 909
    assert trial.allocation.warmup.stop == trial.allocation.measured.start


def test_insufficient_explicit_budget_fails_before_execution_is_constructed(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 5)
    service = TrialAssemblyService(
        selection=SelectionConfigModel(measured_count=4),
        workload=FixedConcurrencyConfig(concurrency=2),
        warmup=RequestCountWarmupPluginConfig(count=2, concurrency=1),
    )

    try:
        service.plan(selection, run_id="run")
    except ValueError as error:
        message = str(error)
    else:
        raise AssertionError("insufficient Selection allocation was accepted")

    assert "before network requests" in message
    assert "eligible=5" in message
    assert "warmup=2, measured=4" in message
    assert "shortfall=1" in message


def test_fixed_concurrency_target_shortage_fails_before_network_requests(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _selection(tmp_path, write_jsonl, 1)
    service = TrialAssemblyService(
        selection=SelectionConfigModel(measured_count=1),
        workload=FixedConcurrencyConfig(concurrency=2),
        warmup=DisabledWarmupPluginConfig(),
    )

    with pytest.raises(
        ValueError, match="measured_count=1 is exact.*requires at least 2 measured units"
    ):
        service.plan(selection, run_id="run")


def test_fixed_session_target_shortage_fails_before_network_requests(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _session_selection(tmp_path, write_jsonl, 1)
    service = TrialAssemblyService(
        selection=SelectionConfigModel(measured_count=1),
        workload=FixedActiveSessionsConfig(
            active_sessions=2,
            max_in_flight_requests=2,
            think_time={"kind": "zero"},
        ),
        warmup=DisabledWarmupPluginConfig(),
    )

    with pytest.raises(
        ValueError, match="measured_count=1 is exact.*requires at least 2 measured units"
    ):
        service.plan(selection, run_id="run")


def test_first_turn_warmup_has_strict_positive_count_and_concurrency() -> None:
    with pytest.raises(ValueError):
        FirstTurnWarmupPluginConfig(count=0, concurrency=1)
    with pytest.raises(ValueError):
        FirstTurnWarmupPluginConfig(count=1, concurrency=0)


def test_warmup_plugin_kind_must_match_the_workload_unit_kind() -> None:
    session_workload = FixedActiveSessionsConfig(
        active_sessions=1,
        max_in_flight_requests=1,
        think_time={"kind": "zero"},
    )
    with pytest.raises(ValueError, match="request warmup requires"):
        TrialAssemblyService(
            selection=SelectionConfigModel(),
            workload=session_workload,
            warmup=RequestCountWarmupPluginConfig(),
        )
    with pytest.raises(ValueError, match="first-turn warmup requires"):
        TrialAssemblyService(
            selection=SelectionConfigModel(),
            workload=FixedConcurrencyConfig(concurrency=1),
            warmup=FirstTurnWarmupPluginConfig(),
        )


def test_session_request_rate_uses_the_same_single_trial_and_first_turn_planners(
    tmp_path: Path, write_jsonl
) -> None:
    selection = _session_selection(tmp_path, write_jsonl, 5)
    workload = SessionRequestRateConfig(
        request_rate=5,
        max_active_sessions=2,
        max_in_flight_requests=2,
        think_time={"kind": "zero"},
        session_admission={
            "kind": "weighted-ready-vs-new",
            "ready_weight": 1,
            "new_session_weight": 1,
        },
    )

    plan = TrialAssemblyService(
        selection=SelectionConfigModel(measured_count=3),
        workload=workload,
        warmup=FirstTurnWarmupPluginConfig(count=2, concurrency=4),
    ).plan(selection, run_id="run")

    trial = plan.trials[0]
    assert [binding.name for binding in plan.plugin_bindings] == ["single", "first-turn"]
    assert (trial.warmup.count, trial.warmup.concurrency) == (2, 4)
    assert (trial.allocation.warmup.start, trial.allocation.warmup.count) == (0, 2)
    assert (trial.allocation.measured.start, trial.allocation.measured.count) == (2, 3)


class _InMemoryProtocolClient:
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


@pytest.mark.asyncio
async def test_independent_single_run_persists_warmup_facts_without_measuring_them(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source = write_jsonl(
        "single-execution.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(5)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared-execution"))
    selection = SelectionAssemblyService(
        tmp_path / "selections-execution", SelectionConfigModel()
    ).apply(prepared, run_id="run")
    assembly = TrialAssemblyService(
        selection=SelectionConfigModel(),
        workload=FixedConcurrencyConfig(concurrency=2),
    ).plan(selection, run_id="run")
    result_db = tmp_path / "results.db"
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://unused",
            model="model",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "work"),
        workload=FixedConcurrencyConfig(concurrency=2),
        results=ResultsConfig(database=result_db, reporters=()),
    )
    database = ResultDatabase(result_db)
    ingestion = PersistedFactIngestion(database, batch_size=1)
    ingestion.begin_run(
        "run",
        effective_config={},
        manifest={
            "plugins": [binding.as_dict() for binding in assembly.plugin_bindings],
            "allocation_hash": assembly.allocation.allocation_hash,
        },
    )
    client = _InMemoryProtocolClient()
    executor = TrialPhaseExecutor(
        run_id="run",
        config=config,
        ingestion=ingestion,
        client=client,
        component_graph=build_component_graph(config),
    )

    result = await executor.execute(assembly.trials[0], selection)
    summary = _project_trial(result_db, result.trial_id)

    assert [request.source_request_id for request in client.requests] == [
        "request-0",
        "request-1",
        "request-2",
        "request-3",
        "request-4",
    ]
    assert result.summary is None
    assert summary.total == summary.succeeded == 4
    feed_resource_tracker.assert_released_once(3)
    with sqlite3.connect(result_db) as connection:
        attempts = connection.execute(
            "SELECT phase, source_request_id FROM request_results ORDER BY rowid"
        ).fetchall()
        logical = connection.execute(
            "SELECT phase, COUNT(*) FROM logical_requests GROUP BY phase ORDER BY phase"
        ).fetchall()
        trial_selection = json.loads(
            connection.execute("SELECT selection_manifest_json FROM trials").fetchone()[0]
        )
    assert attempts == [
        ("warmup", "request-0"),
        ("steady", "request-1"),
        ("steady", "request-2"),
        ("steady", "request-3"),
        ("steady", "request-4"),
    ]
    assert logical == [("steady", 4), ("warmup", 1)]
    assert trial_selection["warmup"] == {
        "count": 1,
        "ids_hash": assembly.trials[0].allocation.warmup_ids_hash,
        "rank_start": 0,
    }
    assert trial_selection["measured"] == {
        "count": 4,
        "ids_hash": assembly.trials[0].allocation.measured_ids_hash,
        "rank_start": 1,
    }


class _FailingWarmupProtocolClient(_InMemoryProtocolClient):
    async def execute(self, spec, observer):
        return replace(
            await super().execute(spec, observer),
            outcome=RequestOutcome.CLIENT_ERROR,
            error_message="warmup failed",
        )


@pytest.mark.asyncio
async def test_warmup_failure_fails_the_trial_and_skips_measured_execution(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source = write_jsonl(
        "single-failure.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(3)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), IndependentRequestBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared-failure"))
    selection = SelectionAssemblyService(
        tmp_path / "selections-failure", SelectionConfigModel()
    ).apply(prepared, run_id="run")
    plan = (
        TrialAssemblyService(
            selection=SelectionConfigModel(),
            workload=FixedConcurrencyConfig(concurrency=2),
        )
        .plan(selection, run_id="run")
        .trials[0]
    )
    result_db = tmp_path / "failure-results.db"
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://unused",
            model="model",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(
            path=source, profile="openai-messages", work_dir=tmp_path / "failure-work"
        ),
        workload=FixedConcurrencyConfig(concurrency=2),
        results=ResultsConfig(database=result_db, reporters=()),
    )
    ingestion = PersistedFactIngestion(ResultDatabase(result_db), batch_size=1)
    ingestion.begin_run("run", effective_config={}, manifest={})
    client = _FailingWarmupProtocolClient()
    executor = TrialPhaseExecutor(
        run_id="run",
        config=config,
        ingestion=ingestion,
        client=client,
        component_graph=build_component_graph(config),
    )

    with pytest.raises(RuntimeError, match="warmup failed for 1 requests"):
        await executor.execute(plan, selection)

    assert [request.source_request_id for request in client.requests] == ["request-0"]
    feed_resource_tracker.assert_released_once(1)
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "failed"
        assert connection.execute(
            "SELECT phase, source_request_id, outcome FROM request_results"
        ).fetchall() == [("warmup", "request-0", "client_error")]


@pytest.mark.asyncio
async def test_session_single_run_uses_an_independent_first_turn_warmup_cohort(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    source = write_jsonl(
        "session-execution.jsonl",
        [
            {
                "id": f"{conversation}-{turn}",
                "conversation_id": conversation,
                "created": turn,
                "messages": [{"role": "user", "content": f"question-{conversation}-{turn}"}],
            }
            for conversation in ("a", "b", "c")
            for turn in range(2)
        ],
    )
    prepared = DatasetPipeline(
        JsonlReader(), OpenAIMessagesNormalizer(), ConversationTraceBuilder()
    ).prepare(source, DatasetPrepareConfig(work_dir=tmp_path / "prepared-session"))
    selection = SelectionAssemblyService(
        tmp_path / "selections-session", SelectionConfigModel()
    ).apply(prepared, run_id="run")
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=2,
        think_time={"kind": "zero"},
    )
    assembly = TrialAssemblyService(selection=SelectionConfigModel(), workload=workload).plan(
        selection, run_id="run"
    )
    trial = assembly.trials[0]

    assert (trial.warmup.kind, trial.warmup.count, trial.warmup.concurrency) == (
        "first-turn",
        1,
        1,
    )
    assert (trial.allocation.warmup.start, trial.allocation.warmup.count) == (0, 1)
    assert (trial.allocation.measured.start, trial.allocation.measured.count) == (1, 2)

    result_db = tmp_path / "session-results.db"
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://unused",
            model="model",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(
            path=source, profile="openai-messages", work_dir=tmp_path / "session-work"
        ),
        workload=workload,
        results=ResultsConfig(database=result_db, reporters=()),
    )
    ingestion = PersistedFactIngestion(ResultDatabase(result_db), batch_size=1)
    ingestion.begin_run("run", effective_config={}, manifest={})
    client = _InMemoryProtocolClient()
    result = await TrialPhaseExecutor(
        run_id="run",
        config=config,
        ingestion=ingestion,
        client=client,
        component_graph=build_component_graph(config),
    ).execute(trial, selection)
    summary = _project_trial(result_db, result.trial_id)

    assert client.requests[0].source_request_id == "a-0"
    assert {request.source_request_id for request in client.requests[1:]} == {
        "b-0",
        "b-1",
        "c-0",
        "c-1",
    }
    assert all(
        "answer:" not in message.content
        for request in client.requests[1:]
        for message in request.input.messages
    )
    assert result.summary is None
    assert summary.total == summary.succeeded == 4
    assert summary.sessions_started == summary.sessions_completed == 2
    feed_resource_tracker.assert_released_once(3)
    with sqlite3.connect(result_db) as connection:
        sessions = connection.execute(
            "SELECT phase, source_unit_id, turns_started, turns_completed "
            "FROM session_results ORDER BY phase, source_unit_id"
        ).fetchall()
        requests = connection.execute(
            "SELECT phase, source_request_id FROM request_results ORDER BY rowid"
        ).fetchall()
        logical = connection.execute(
            "SELECT phase, COUNT(*) FROM logical_requests GROUP BY phase ORDER BY phase"
        ).fetchall()
    assert [(phase, started, completed) for phase, _unit, started, completed in sessions] == [
        ("steady", 2, 2),
        ("steady", 2, 2),
        ("warmup", 1, 1),
    ]
    assert len({unit for _phase, unit, _started, _completed in sessions}) == 3
    assert requests[0] == ("warmup", "a-0")
    assert logical == [("steady", 4), ("warmup", 1)]


@pytest.mark.asyncio
async def test_session_request_rate_runs_through_the_same_frozen_session_cohorts(
    tmp_path: Path, write_jsonl, feed_resource_tracker
) -> None:
    selection = _session_selection(tmp_path, write_jsonl, 3)
    source = tmp_path / "single-run-sessions.jsonl"
    workload = SessionRequestRateConfig(
        request_rate=1000,
        max_active_sessions=2,
        max_in_flight_requests=2,
        think_time={"kind": "zero"},
        session_admission={
            "kind": "weighted-ready-vs-new",
            "ready_weight": 1,
            "new_session_weight": 1,
        },
    )
    trial = (
        TrialAssemblyService(selection=SelectionConfigModel(), workload=workload)
        .plan(selection, run_id="run")
        .trials[0]
    )
    result_db = tmp_path / "session-rate-results.db"
    config = EffectiveConfig(
        target=TargetConfig(
            base_url="http://unused",
            model="model",
            protocol={"kind": "openai-chat", "stream": False},
        ),
        dataset=DatasetConfig(
            path=source, profile="openai-messages", work_dir=tmp_path / "session-rate-work"
        ),
        workload=workload,
        results=ResultsConfig(database=result_db, reporters=()),
    )
    ingestion = PersistedFactIngestion(ResultDatabase(result_db), batch_size=1)
    ingestion.begin_run("run", effective_config={}, manifest={})
    client = _InMemoryProtocolClient()

    result = await TrialPhaseExecutor(
        run_id="run",
        config=config,
        ingestion=ingestion,
        client=client,
        component_graph=build_component_graph(config),
    ).execute(trial, selection)
    summary = _project_trial(result_db, result.trial_id)

    assert len(client.requests) == 3
    assert result.summary is None
    assert summary.total == summary.succeeded == 2
    assert summary.sessions_started == summary.sessions_completed == 2
    feed_resource_tracker.assert_released_once(3)
    with sqlite3.connect(result_db) as connection:
        assert connection.execute(
            "SELECT phase, COUNT(*) FROM session_results GROUP BY phase ORDER BY phase"
        ).fetchall() == [("steady", 2), ("warmup", 1)]
