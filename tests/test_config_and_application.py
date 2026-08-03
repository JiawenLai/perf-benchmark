from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from pydantic import ValidationError

import perf_benchmark.application as application_module
from perf_benchmark.application import run_benchmark
from perf_benchmark.application.components import build_component_graph
from perf_benchmark.core.events import RequestCompleted, TrialFailed
from perf_benchmark.core.runtime import DrainTimeoutError
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.datasets.pipeline.feed import SqliteWorkloadFeed
from perf_benchmark.results.reducer import OnlineMetricsReducer
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.ingestion import ResultPersistenceError
from perf_benchmark.cli import main
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    ArrivalGapApproximationThinkTimeConfig,
    DatasetConfig,
    DisabledWarmupPluginConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FixedThinkTimeConfig,
    HistoricalReplayConfig,
    MetadataConfig,
    ResultsConfig,
    QualityConfig,
    RecordedCompletionGapThinkTimeConfig,
    RecordedContextConfig,
    RequestRateConfig,
    RequestMetricCriterionConfig,
    SelectionConfigModel,
    SessionRequestRateConfig,
    SweepTrialPlannerPluginConfig,
    TargetConfig,
    TrialMetricCriterionConfig,
    WeightedReadyVsNewAdmissionConfig,
    ZeroThinkTimeConfig,
    load_effective_config,
)


def _write_config(path: Path, dataset_path: Path, result_path: Path) -> None:
    path.write_text(
        f"""
[target]
base_url = "http://127.0.0.1:8000"
model = "model-a"
api_key = "secret"

[target.protocol]
kind = "openai-chat"
stream = false

[dataset]
path = {str(dataset_path)!r}
work_dir = {str(path.parent / "work")!r}

[dataset.reader]
kind = "jsonl"

[dataset.adapter]
kind = "openai-messages"

[dataset.builder]
kind = "independent-request"

[workload]
kind = "fixed-concurrency"
concurrency = 2

[results]
database = {str(result_path)!r}
reporters = []
""",
        encoding="utf-8",
    )


def test_toml_load_and_override_are_typed(tmp_path: Path) -> None:
    dataset = tmp_path / "data.jsonl"
    dataset.write_text("", encoding="utf-8")
    config_path = tmp_path / "config.toml"
    _write_config(config_path, dataset, tmp_path / "result.db")

    config = load_effective_config(
        config_path,
        overrides=[
            "workload.concurrency=4",
            "workload.drain_timeout_s=2",
            "target.protocol.stream=true",
        ],
    )

    assert config.workload.kind == "fixed-concurrency"
    assert config.workload.concurrency == 4
    assert config.workload.drain_timeout_s == 2
    assert config.target.protocol.stream is True
    assert config.dataset.path == dataset


def test_redacted_config_never_contains_api_key(tmp_path: Path) -> None:
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m", api_key="secret"),
        dataset=DatasetConfig(path=tmp_path / "data.jsonl", adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
        selection=SelectionConfigModel(),
        workload=FixedConcurrencyConfig(concurrency=1),
        results=ResultsConfig(database=tmp_path / "result.db", reporters=()),
    )

    redacted = config.redacted_dict()

    assert redacted["target"]["api_key"] == "**********"
    assert "secret" not in str(redacted)


def test_invalid_fixed_concurrency_is_rejected() -> None:
    with pytest.raises(ValidationError):
        FixedConcurrencyConfig(concurrency=0)


def test_metadata_uses_cpu_and_rejects_removed_legacy_fields() -> None:
    metadata = MetadataConfig(
        cpu="Intel Xeon Platinum 8468V",
        gpu="NVIDIA H20",
        gpu_count=8,
        replica_count=2,
        engine="vllm",
        engine_params={"enable_prefix_caching": True},
        software_info={"version": "0.10.1"},
        hardware_info={"memory_gb": 96},
    )

    assert metadata.model_dump() == {
        "cpu": "Intel Xeon Platinum 8468V",
        "gpu": "NVIDIA H20",
        "gpu_count": 8,
        "replica_count": 2,
        "engine_params": {"enable_prefix_caching": True},
        "engine": "vllm",
        "software_info": {"version": "0.10.1"},
        "hardware_info": {"memory_gb": 96},
    }
    with pytest.raises(ValidationError, match="case_id"):
        MetadataConfig.model_validate({"case_id": "legacy-case"})
    with pytest.raises(ValidationError, match="arch"):
        MetadataConfig.model_validate({"arch": "x86"})
    for removed in ("gpu_num", "replicas", "backend", "other_params"):
        with pytest.raises(ValidationError, match=removed):
            MetadataConfig.model_validate({removed: "legacy"})


def test_quality_criteria_are_typed_and_metrics_are_unique() -> None:
    quality = QualityConfig(
        goodput=(
            RequestMetricCriterionConfig(metric="ttft_ms", operator="<=", threshold=500),
            RequestMetricCriterionConfig(metric="decode_throughput", operator=">=", threshold=10),
        ),
        sweep_guard=(TrialMetricCriterionConfig(metric="ttft_p95", operator="<=", threshold=1000),),
    )

    assert quality.sweep_guard[0].metric == "ttft_p95"
    with pytest.raises(ValidationError, match="duplicate"):
        QualityConfig(
            goodput=(
                RequestMetricCriterionConfig(metric="ttft_ms", operator="<=", threshold=500),
                RequestMetricCriterionConfig(metric="ttft_ms", operator="<", threshold=1000),
            )
        )


def test_threshold_tolerance_is_bounded_percentage() -> None:
    assert (
        SweepTrialPlannerPluginConfig(
            concurrencies=(1, 2)
        ).threshold_tolerance_pct
        == 5
    )
    with pytest.raises(ValidationError, match="less than or equal to 100"):
        SweepTrialPlannerPluginConfig(
            concurrencies=(1, 2),
            threshold_tolerance_pct=101,
        )


def test_dataset_memory_sub_budgets_must_fit_total_budget(tmp_path: Path) -> None:
    valid = DatasetConfig(
        path=tmp_path / "data.jsonl",
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
        memory_budget_mb=16,
        ingest_batch_bytes=4 * 1024 * 1024,
        prefetch_mb=8,
    )
    assert valid.memory_budget_mb == 16

    with pytest.raises(ValidationError, match="memory budget"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            memory_budget_mb=16,
            ingest_batch_bytes=4 * 1024 * 1024,
            prefetch_mb=9,
        )


def test_scheduler_memory_limits_use_canonical_mb_configuration(tmp_path: Path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "data.jsonl",
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
        prefetch_mb=8,
    )
    context = AppendActualOutputContextConfig(max_mb=2)

    assert dataset.model_dump()["prefetch_mb"] == 8
    assert context.model_dump()["max_mb"] == 2
    assert "prefetch_bytes" not in dataset.model_dump()
    assert "max_bytes" not in context.model_dump()


def test_retired_scheduler_byte_limits_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="prefetch_bytes"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            prefetch_bytes=7,
        )
    with pytest.raises(ValidationError, match="max_bytes"):
        AppendActualOutputContextConfig(max_bytes=11)


def test_scheduler_mb_configuration_does_not_accept_retired_byte_fields(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="prefetch_bytes"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            prefetch_mb=8,
            prefetch_bytes=8 * 1024 * 1024,
        )
    with pytest.raises(ValidationError, match="max_bytes"):
        AppendActualOutputContextConfig(max_mb=8, max_bytes=8 * 1024 * 1024)


@pytest.mark.parametrize("invalid", [True, "8", 1e308])
def test_scheduler_memory_limits_reject_coercive_values(tmp_path: Path, invalid) -> None:
    with pytest.raises(ValidationError):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            prefetch_mb=invalid,
        )
    with pytest.raises(ValidationError):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            prefetch_bytes=invalid,
        )
    with pytest.raises(ValidationError):
        AppendActualOutputContextConfig(max_mb=invalid)
    with pytest.raises(ValidationError):
        AppendActualOutputContextConfig(max_bytes=invalid)


def test_scheduler_mb_limits_stay_strict_when_configs_are_copied(tmp_path: Path) -> None:
    dataset = DatasetConfig(
        path=tmp_path / "data.jsonl",
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
        prefetch_mb=8,
    )
    context = AppendActualOutputContextConfig(max_mb=2)

    with pytest.raises(ValidationError):
        dataset.prefetch_mb = 16
    with pytest.raises(ValidationError):
        context.max_mb = 4
    assert dataset.model_copy(update={"prefetch_mb": 16}).prefetch_mb == 16
    assert context.model_copy(update={"max_mb": 4}).max_mb == 4
    with pytest.raises(ValueError, match="too large"):
        dataset.model_copy(update={"prefetch_mb": 1e308})
    with pytest.raises(ValueError, match="too large"):
        context.model_copy(update={"max_mb": 1e308})


def test_dataset_builder_options_cannot_form_meaningless_combinations(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValidationError, match="user-key fallback"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
            idle_gap_seconds=30,
        )
    config = DatasetConfig(
        path=tmp_path / "data.jsonl",
        adapter={"kind": "openai-messages"},
        work_dir=tmp_path / "work",
        allow_user_key_fallback=True,
    )
    assert config.idle_gap_seconds is None


def test_session_workload_requires_conversation_units(tmp_path: Path) -> None:
    source = tmp_path / "data.jsonl"
    source.touch()
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=source,
            adapter={"kind": "openqa"},
            work_dir=tmp_path / "work",
        ),
        workload=FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time=ZeroThinkTimeConfig(),
        ),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )

    with pytest.raises(ValueError, match="requires 'conversation' units"):
        build_component_graph(config)


def test_session_workload_requires_explicit_typed_think_time() -> None:
    with pytest.raises(ValidationError):
        FixedActiveSessionsConfig.model_validate(
            {
                "active_sessions": 2,
                "max_in_flight_requests": 2,
            }
        )

    workload = FixedActiveSessionsConfig.model_validate(
        {
            "active_sessions": 2,
            "max_in_flight_requests": 3,
            "think_time": {"kind": "fixed", "seconds": 1.5},
            "context": {"kind": "append-actual-output", "max_mb": 2},
        }
    )

    assert isinstance(workload.think_time, FixedThinkTimeConfig)
    assert isinstance(workload.context, AppendActualOutputContextConfig)
    assert workload.context.max_mb == 2


def test_session_request_rate_requires_explicit_admission_policy() -> None:
    with pytest.raises(ValidationError):
        SessionRequestRateConfig.model_validate(
            {
                "request_rate": 10,
                "arrival": "deterministic",
                "max_active_sessions": 2,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "zero"},
            }
        )


def test_policy_enums_dump_as_stable_config_strings() -> None:
    workload = SessionRequestRateConfig.model_validate(
        {
            "request_rate": 10,
            "arrival": "gamma",
            "max_active_sessions": 2,
            "max_in_flight_requests": 2,
            "think_time": {
                "kind": "distribution",
                "distribution": "lognormal",
                "mean_seconds": 1,
                "stddev_seconds": 0.5,
            },
            "session_admission": {
                "kind": "weighted-ready-vs-new",
                "ready_weight": 1,
                "new_session_weight": 1,
            },
            "ready_dispatch": "random",
            "error_policy": "retry-turn",
        }
    )
    dumped = workload.model_dump(mode="json")

    assert dumped["arrival"] == "gamma"
    assert dumped["think_time"]["distribution"] == "lognormal"
    assert dumped["ready_dispatch"] == "random"
    assert dumped["error_policy"] == "retry-turn"



def test_removed_workload_first_turn_warmup_is_rejected() -> None:
    with pytest.raises(ValidationError, match="warmup_first_turn"):
        FixedActiveSessionsConfig(
            active_sessions=1,
            max_in_flight_requests=1,
            think_time=ZeroThinkTimeConfig(),
            context=RecordedContextConfig(),
            warmup_first_turn=True,
        )


@pytest.mark.parametrize(
    ("kind", "expected_type"),
    [
        ("recorded-completion-gap", RecordedCompletionGapThinkTimeConfig),
        ("arrival-gap-approximation", ArrivalGapApproximationThinkTimeConfig),
    ],
)
def test_recorded_think_time_modes_are_typed(kind, expected_type) -> None:
    workload = FixedActiveSessionsConfig.model_validate(
        {
            "active_sessions": 1,
            "max_in_flight_requests": 1,
            "think_time": {"kind": kind},
        }
    )

    assert isinstance(workload.think_time, expected_type)


def test_validate_cli_does_not_run_benchmark(tmp_path: Path) -> None:
    dataset = tmp_path / "data.jsonl"
    dataset.write_text("", encoding="utf-8")
    config_path = tmp_path / "config.toml"
    _write_config(config_path, dataset, tmp_path / "result.db")

    assert main(["validate", "--config", str(config_path)]) == 0
    assert not (tmp_path / "result.db").exists()


@asynccontextmanager
async def _chat_server(handler=None):
    async def default_handler(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler or default_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_application_enters_one_phase_execution_seam_per_trial(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    event_loop_thread = threading.get_ident()
    projection_threads = []
    assembly_threads = []
    project_run = application_module.complete_run_projection
    plan = application_module.prepare_trial_run

    def record_projection_thread(*args, **kwargs):
        projection_threads.append(threading.get_ident())
        return project_run(*args, **kwargs)

    monkeypatch.setattr(
        application_module, "complete_run_projection", record_projection_thread
    )

    def record_trial_plan_thread(*args, **kwargs):
        assembly_threads.append(threading.get_ident())
        return plan(*args, **kwargs)

    monkeypatch.setattr(
        application_module, "prepare_trial_run", record_trial_plan_thread
    )
    source = write_jsonl(
        "requests.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(5)
        ],
    )
    result_db = tmp_path / "results.db"

    async with _chat_server() as base_url:
        config = EffectiveConfig(
            target=TargetConfig(
                base_url=base_url,
                model="m",
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
            selection=SelectionConfigModel(),
            workload=FixedConcurrencyConfig(concurrency=2),
            quality=QualityConfig(
                goodput=(RequestMetricCriterionConfig(metric="e2e_ms", operator="<", threshold=0),),
                sweep_guard=(
                    TrialMetricCriterionConfig(
                        metric="request_throughput", operator="<", threshold=0
                    ),
                ),
            ),
            results=ResultsConfig(database=result_db, reporters=()),
        )
        result = await run_benchmark(config)

    assert len(result.run_id) == 32
    assert projection_threads and all(
        thread != event_loop_thread for thread in projection_threads
    )
    assert len(assembly_threads) == 1
    assert all(thread != event_loop_thread for thread in assembly_threads)
    assert [trial.trial_id for trial in result.trials] == [result.trial_id]
    assert (result.summary.total, result.summary.succeeded, result.summary.failed) == (4, 4, 0)
    assert result.summary.goodput.qualified == 0
    assert result.summary.sweep_guard.passed is False
    assert result.summary.sweep_guard.checks[0].metric == "request_throughput"
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "completed"
        assert connection.execute("SELECT COUNT(*) FROM trials").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 5
        manifest = json.loads(connection.execute("SELECT manifest_json FROM runs").fetchone()[0])
        minimum, maximum = connection.execute(
            "SELECT MIN(started_ns-scheduled_ns), MAX(started_ns-scheduled_ns) FROM request_results"
        ).fetchone()
        assert minimum >= 0 and maximum > 0
    scheduling = manifest["scheduling"][result.trial_id]["measured"]
    assert set(manifest["scheduling"]) == {result.trial_id}
    assert manifest["scheduling_contract_version"] == "2"
    assert scheduling["scheduling_contract_version"] == "2"
    assert len(scheduling["scheduling_policy_hash"]) == 64
    assert [binding["order"] for binding in scheduling["bindings"]] == list(range(7))
    assert all(
        {"category", "name", "version", "config", "criticality"} <= binding.keys()
        for binding in scheduling["bindings"]
    )


@pytest.mark.asyncio
async def test_skip_first_turn_excludes_single_turn_sessions_before_target_preflight(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "skip-first-turn.jsonl",
        [
            {
                "id": f"{conversation}-{turn}",
                "conversation_id": conversation,
                "created": index * 10 + turn,
                "messages": [{"role": "user", "content": f"{conversation}/{turn}"}],
            }
            for index, (conversation, turns) in enumerate((("a", 1), ("b", 1), ("c", 2)))
            for turn in range(turns)
        ],
    )
    preflights = 0

    async def preflight(*_args, **_kwargs):
        nonlocal preflights
        preflights += 1
        return "m"

    monkeypatch.setattr(application_module, "preflight_model", preflight)
    result_db = tmp_path / "skip-first-turn.db"
    with pytest.raises(ValueError, match="eligible_count=1.*required=2"):
        await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(base_url="http://unused", model="m"),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    builder={"kind": "conversation-trace"},
                    work_dir=tmp_path / "skip-first-turn-work",
                ),
                workload=FixedActiveSessionsConfig(
                    active_sessions=2,
                    max_in_flight_requests=2,
                    skip_first_turn=True,
                    think_time=ZeroThinkTimeConfig(),
                ),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    assert preflights == 0
    assert not result_db.exists()


@pytest.mark.asyncio
async def test_application_resume_skips_completed_repetition_and_finishes_point(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    async def delayed_response(_request):
        await asyncio.sleep(0.005)
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
        )

    source = write_jsonl(
        "resume-repetitions.jsonl",
        [
            {
                "id": f"request-{index}",
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(6)
        ],
    )
    result_db = tmp_path / "resume.db"
    original_execute = application_module.TrialPhaseExecutor.execute
    first_attempts: list[str] = []

    async def interrupt_after_one(self, plan, selection):
        first_attempts.append(plan.trial_id)
        if len(first_attempts) == 2:
            raise RuntimeError("simulated interruption")
        return await original_execute(self, plan, selection)

    async with _chat_server(delayed_response) as base_url:
        config = EffectiveConfig(
            target=TargetConfig(
                base_url=base_url,
                model="m",
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(
                path=source,
                adapter={"kind": "openai-messages"},
                work_dir=tmp_path / "work",
            ),
            selection=SelectionConfigModel(),
            workload=FixedConcurrencyConfig(concurrency=1),
            trials=SweepTrialPlannerPluginConfig(
                concurrencies=(1,),
                repetitions=3,
                min_valid_repetitions=3,
            ),
            warmup=DisabledWarmupPluginConfig(),
            quality=QualityConfig(steady={"min_duration_s": 0.000001}),
            results=ResultsConfig(database=result_db, reporters=()),
        )
        monkeypatch.setattr(
            application_module.TrialPhaseExecutor, "execute", interrupt_after_one
        )
        with pytest.raises(RuntimeError, match="simulated interruption"):
            await run_benchmark(config, resume_run_id="resume-run")

        resumed_attempts: list[str] = []

        async def record_resumed(self, plan, selection):
            resumed_attempts.append(plan.trial_id)
            return await original_execute(self, plan, selection)

        monkeypatch.setattr(
            application_module.TrialPhaseExecutor, "execute", record_resumed
        )
        result = await run_benchmark(config, resume_run_id="resume-run")

        async def fail_if_executed(self, plan, selection):
            raise AssertionError(f"completed Trial executed again: {plan.trial_id}")

        monkeypatch.setattr(
            application_module.TrialPhaseExecutor, "execute", fail_if_executed
        )
        completed_result = await run_benchmark(config, resume_run_id="resume-run")

    assert first_attempts[0] not in resumed_attempts
    assert len(resumed_attempts) == 2
    assert result.run_id == "resume-run"
    expected_trials = [f"resume-run-point-0001-rep-{index:03d}" for index in range(1, 4)]
    assert [trial.trial_id for trial in result.trials] == expected_trials
    assert [trial.trial_id for trial in completed_result.trials] == expected_trials
    assert all(trial.summary.succeeded for trial in completed_result.trials)
    with sqlite3.connect(result_db) as connection:
        statuses = connection.execute(
            "SELECT status, COUNT(*) FROM trials GROUP BY status"
        ).fetchall()
        point = connection.execute(
            "SELECT value FROM metric_points WHERE scope='sweep-point' "
            "AND metric='repetition_qualified'"
        ).fetchone()
    assert statuses == [("completed", 3)]
    assert point == (1.0,)


@pytest.mark.asyncio
async def test_application_resume_refuses_existing_incomplete_trial(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "resume-incomplete.jsonl",
        [
            {"id": "request", "messages": [{"role": "user", "content": "hello"}]},
            {"id": "request-2", "messages": [{"role": "user", "content": "again"}]},
        ],
    )
    result_db = tmp_path / "resume-incomplete.db"
    original_execute = application_module.TrialPhaseExecutor.execute

    async def leave_running_trial(self, plan, selection):
        self.ingestion.begin_trial(
            plan.trial_id,
            self.run_id,
            workload_kind=plan.workload.kind,
            config=plan.workload.model_dump(mode="json"),
        )
        raise RuntimeError("simulated process loss")

    async with _chat_server() as base_url:
        config = EffectiveConfig(
            target=TargetConfig(
                base_url=base_url,
                model="m",
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(
                path=source,
                adapter={"kind": "openai-messages"},
                work_dir=tmp_path / "work",
            ),
            workload=FixedConcurrencyConfig(concurrency=1),
            results=ResultsConfig(database=result_db, reporters=()),
        )
        monkeypatch.setattr(
            application_module.TrialPhaseExecutor, "execute", leave_running_trial
        )
        with pytest.raises(RuntimeError, match="simulated process loss"):
            await run_benchmark(config, resume_run_id="incomplete-run")

        monkeypatch.setattr(
            application_module.TrialPhaseExecutor, "execute", original_execute
        )
        with pytest.raises(ValueError, match="refuses to overwrite.*incomplete Trial"):
            await run_benchmark(config, resume_run_id="incomplete-run")


@pytest.mark.asyncio
async def test_cancellation_waits_for_run_projection_before_marking_failed(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "cancel-run-projection.jsonl",
        [{"id": "request", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "cancel-run-projection.db"
    projection_started, release_projection = threading.Event(), threading.Event()
    project_run = application_module.complete_run_projection

    def blocking_projection(*args, **kwargs):
        projection_started.set()
        assert release_projection.wait(timeout=2)
        return project_run(*args, **kwargs)

    monkeypatch.setattr(
        application_module, "complete_run_projection", blocking_projection
    )
    async with _chat_server() as base_url:
        task = asyncio.create_task(
            run_benchmark(
                EffectiveConfig(
                    target=TargetConfig(
                        base_url=base_url,
                        model="m",
                        protocol={"kind": "openai-chat", "stream": False},
                    ),
                    dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
                    workload=FixedConcurrencyConfig(concurrency=1),
                    warmup=DisabledWarmupPluginConfig(),
                    results=ResultsConfig(database=result_db, reporters=()),
                )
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
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "failed"


@pytest.mark.asyncio
async def test_mysql_sink_preflights_and_preserves_canonical_local_results(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "remote-only.jsonl",
        [{"id": "request", "messages": [{"role": "user", "content": "hello"}]}],
    )
    result_db = tmp_path / "remote-only.db"
    checked: list[str] = []

    def check_remote(config, _plugin=None) -> None:
        checked.append(config.host)

    async def sync_remote(*_args) -> bool:
        return True

    monkeypatch.setattr("perf_benchmark.application._check_mysql_connection", check_remote)
    monkeypatch.setattr("perf_benchmark.application._sync_mysql_outbox", sync_remote)

    async with _chat_server() as base_url:
        await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work-remote"),
                workload=FixedConcurrencyConfig(concurrency=1),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(
                    database=result_db,
                    reporters=(),
                    sinks=(
                        {
                            "kind": "mysql",
                            "host": "mysql.example",
                            "password": "secret",
                        },
                    ),
                ),
            )
        )

    assert checked == ["mysql.example"]
    assert result_db.exists()


@pytest.mark.asyncio
async def test_application_persists_drain_timeout_and_cancelled_attempt(
    tmp_path: Path, write_jsonl
) -> None:
    release = asyncio.Event()

    async def blocked(_request: web.Request):
        await release.wait()
        return web.json_response({})

    source = write_jsonl(
        "blocked.jsonl",
        [{"id": "request", "messages": [{"role": "user", "content": "x"}]}],
    )
    result_db = tmp_path / "drain.db"
    async with _chat_server(blocked) as base_url:
        config = EffectiveConfig(
            target=TargetConfig(
                base_url=base_url,
                model="m",
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
                workload=RequestRateConfig(
                request_rate=1,
                arrival="deterministic",
                max_in_flight_requests=1,
                    drain_timeout_s=0.01,
                ),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(database=result_db, reporters=()),
        )
        try:
            with pytest.raises(DrainTimeoutError):
                await run_benchmark(config)
        finally:
            release.set()

    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "drain_timeout"
        assert connection.execute("SELECT outcome, phase FROM request_results").fetchone() == (
            "cancelled",
            "drain",
        )


@pytest.mark.asyncio
async def test_client_construction_failure_marks_started_run_failed(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "requests.jsonl",
        [{"id": "request", "messages": [{"role": "user", "content": "x"}]}],
    )
    result_db = tmp_path / "results.db"

    def fail_client(*_args, **_kwargs):
        raise RuntimeError("opaque-credential")

    async def preflight(*_args, **_kwargs):
        return "m"

    monkeypatch.setattr("perf_benchmark.application.preflight_model", preflight)
    monkeypatch.setattr("perf_benchmark.application.build_protocol_client", fail_client)
    with pytest.raises(RuntimeError, match="opaque-credential"):
        await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url="http://localhost",
                    model="m",
                    api_key="opaque-credential",
                ),
                dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
                workload=FixedConcurrencyConfig(concurrency=1),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status, error FROM runs").fetchone() == (
            "failed",
            "**********",
        )


@pytest.mark.asyncio
async def test_result_writer_failure_marks_trial_incomplete_without_deadlock(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "persistence.jsonl",
        [{"id": "request", "messages": [{"role": "user", "content": "x"}]}],
    )
    result_db = tmp_path / "failed-results.db"

    def fail_write(_path, _batch):
        raise sqlite3.OperationalError("disk is full")

    events = []

    class RecordingPublisher(EventPublisher):
        async def publish(self, *args, **kwargs):
            event = await super().publish(*args, **kwargs)
            events.append(event)
            return event

    monkeypatch.setattr("perf_benchmark.results.ingestion._write_batch", fail_write)
    monkeypatch.setattr(
        "perf_benchmark.application.phase_execution.engine_events.EventPublisher",
        RecordingPublisher,
    )
    async with _chat_server() as base_url:
        with pytest.raises(ResultPersistenceError, match="disk is full"):
            await asyncio.wait_for(
                run_benchmark(
                    EffectiveConfig(
                        target=TargetConfig(
                            base_url=base_url,
                            model="m",
                            protocol={"kind": "openai-chat", "stream": False},
                        ),
                        dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "work"),
                        workload=FixedConcurrencyConfig(concurrency=1),
                        warmup=DisabledWarmupPluginConfig(),
                        results=ResultsConfig(
                            database=result_db,
                            reporters=(),
                            batch_size=1,
                            queue_size=1,
                        ),
                    )
                ),
                timeout=2,
            )

    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "failed"
        assert (
            connection.execute("SELECT status FROM trials").fetchone()[0]
            == "incomplete_persistence"
        )
    assert isinstance(events[-1].payload, TrialFailed)
    assert events[-1].payload.error_type == "ResultPersistenceError"


@pytest.mark.asyncio
async def test_metrics_failure_marks_trial_and_run_failed(
    tmp_path: Path, write_jsonl, monkeypatch
) -> None:
    source = write_jsonl(
        "metrics-failure.jsonl",
        [{"id": "request", "messages": [{"role": "user", "content": "x"}]}],
    )
    result_db = tmp_path / "metrics-failure.db"
    original = OnlineMetricsReducer.feed
    run_trial = LoadEngine.run_trial
    feeds = []

    def fail_result(self, event):
        if isinstance(event.payload, RequestCompleted):
            raise RuntimeError("metrics reducer failed")
        return original(self, event)

    async def capture_feed(self, trial):
        feeds.append(trial.feed)
        return await run_trial(self, trial)

    monkeypatch.setattr(OnlineMetricsReducer, "feed", fail_result)
    monkeypatch.setattr(LoadEngine, "run_trial", capture_feed)
    async with _chat_server() as base_url:
        with pytest.raises(RuntimeError, match="metrics reducer failed"):
            await run_benchmark(
                EffectiveConfig(
                    target=TargetConfig(
                        base_url=base_url,
                        model="m",
                        protocol={"kind": "openai-chat", "stream": False},
                    ),
                    dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / "metrics-work"),
                    workload=FixedConcurrencyConfig(concurrency=1),
                    warmup=DisabledWarmupPluginConfig(),
                    results=ResultsConfig(database=result_db, reporters=()),
                )
            )

    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "failed"
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "failed"
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 0
    assert len(feeds) == 1 and isinstance(feeds[0], SqliteWorkloadFeed)
    with pytest.raises(RuntimeError, match="closed"):
        await feeds[0].fetch_units_async()


@pytest.mark.asyncio
async def test_application_cancellation_closes_session_feed_once(
    tmp_path: Path, write_jsonl, monkeypatch, feed_resource_tracker
) -> None:
    source = write_jsonl(
        "cancel-session.jsonl",
        [
            {
                "id": "turn",
                "conversation_id": "conversation",
                "created": 1,
                "messages": [{"role": "user", "content": "hello"}],
            }
        ],
    )
    entered = asyncio.Event()
    feeds = []

    async def block_engine(_engine, trial):
        feeds.append(trial.feed)
        await trial.feed.fetch_units_async(1, 1024 * 1024)
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(LoadEngine, "run_trial", block_engine)
    async with _chat_server() as base_url:
        task = asyncio.create_task(
            run_benchmark(
                EffectiveConfig(
                    target=TargetConfig(
                        base_url=base_url,
                        model="m",
                        protocol={"kind": "openai-chat", "stream": False},
                    ),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "openai-messages"},
                        work_dir=tmp_path / "cancel-session-work",
                        builder={"kind": "conversation-trace"},
                    ),
                    workload=FixedActiveSessionsConfig(
                        active_sessions=1,
                        max_in_flight_requests=1,
                        think_time=ZeroThinkTimeConfig(),
                    ),
                    warmup=DisabledWarmupPluginConfig(),
                    results=ResultsConfig(
                        database=tmp_path / "cancel-session.db", reporters=()
                    ),
                )
            )
        )
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert len(feeds) == 1
    feed_resource_tracker.assert_released_once(1)
    with pytest.raises(RuntimeError, match="closed"):
        await feeds[0].fetch_units_async()


@pytest.mark.asyncio
async def test_application_engine_failure_releases_session_feed_once(
    tmp_path: Path, write_jsonl, monkeypatch, feed_resource_tracker
) -> None:
    source = write_jsonl(
        "failed-session.jsonl",
        [
            {
                "id": "turn",
                "conversation_id": "conversation",
                "created": 1,
                "messages": [{"role": "user", "content": "hello"}],
            }
        ],
    )

    async def fail_engine(_engine, trial):
        await trial.feed.fetch_units_async(1, 1024 * 1024)
        raise RuntimeError("engine failed")

    monkeypatch.setattr(LoadEngine, "run_trial", fail_engine)
    async with _chat_server() as base_url:
        with pytest.raises(RuntimeError, match="engine failed"):
            await run_benchmark(
                EffectiveConfig(
                    target=TargetConfig(
                        base_url=base_url,
                        model="m",
                        protocol={"kind": "openai-chat", "stream": False},
                    ),
                    dataset=DatasetConfig(
                        path=source,
                        adapter={"kind": "openai-messages"},
                        work_dir=tmp_path / "failed-session-work",
                        builder={"kind": "conversation-trace"},
                    ),
                    workload=FixedActiveSessionsConfig(
                        active_sessions=1,
                        max_in_flight_requests=1,
                        think_time=ZeroThinkTimeConfig(),
                    ),
                    warmup=DisabledWarmupPluginConfig(),
                    results=ResultsConfig(
                        database=tmp_path / "failed-session.db", reporters=()
                    ),
                )
            )

    feed_resource_tracker.assert_released_once(1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "workload",
    [
        RequestRateConfig(
            request_rate=1000,
            arrival="deterministic",
            max_in_flight_requests=2,
        ),
        HistoricalReplayConfig(time_scale=1000, max_in_flight_requests=2),
    ],
)
async def test_application_routes_open_loop_modes_through_same_engine(
    tmp_path: Path, write_jsonl, workload
) -> None:
    source = write_jsonl(
        "timed.jsonl",
        [
            {
                "id": f"request-{index}",
                "created": 1000 + index,
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(3)
        ],
    )
    async with _chat_server() as base_url:
        config = EffectiveConfig(
            target=TargetConfig(
                base_url=base_url,
                model="m",
                protocol={"kind": "openai-chat", "stream": False},
            ),
            dataset=DatasetConfig(path=source, adapter={"kind": "openai-messages"}, work_dir=tmp_path / workload.kind),
            selection=SelectionConfigModel(
                orderer={
                    "kind": (
                        "historical-start-time"
                        if workload.kind == "historical-replay"
                        else "preserve"
                    )
                },
            ),
            workload=workload,
            warmup=DisabledWarmupPluginConfig(),
            results=ResultsConfig(
                database=tmp_path / f"{workload.kind}.db",
                reporters=(),
            ),
        )

        result = await run_benchmark(config)

    assert result.summary.total == result.summary.succeeded == 3
    report = ReportService(config.results.database).load_trial(result.trial_id)
    assert report.diagnostics["target_request_rate"] == getattr(workload, "request_rate", None)
    assert report.diagnostics["actual_request_rate"] > 0
    assert report.diagnostics["actual_request_rate"] == report.diagnostics[
        "admitted_logical_request_rate"
    ]
    assert report.diagnostics["attempt_send_rate"] >= report.diagnostics[
        "admitted_logical_request_rate"
    ]
    rendered = (
        ReportService(config.results.database)
        .export(result.trial_id, "html", tmp_path / f"{workload.kind}.html")
        .read_text(encoding="utf-8")
    )
    assert all(
        field in rendered
        for field in (
            "target_request_rate",
            "actual_request_rate",
            "admitted_logical_request_rate",
            "attempt_send_rate",
            "unmet_permits",
            "max_dispatch_lag_ms",
        )
    )


@pytest.mark.asyncio
async def test_application_routes_fixed_active_sessions_with_conversation_builder(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "conversations.jsonl",
        [
            {
                "id": f"{conversation}-{turn}",
                "conversation_id": conversation,
                "token_name": f"user-{conversation}",
                "created": 1000 + turn,
                "messages": [{"role": "user", "content": f"{conversation}/{turn}"}],
            }
            for conversation in ("a", "b", "c")
            for turn in range(2)
        ],
    )
    result_db = tmp_path / "sessions.db"

    async with _chat_server() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "session-work",
                    builder={"kind": "conversation-trace"},
                ),
                selection=SelectionConfigModel(),
                workload=FixedActiveSessionsConfig(
                    active_sessions=2,
                    max_in_flight_requests=2,
                    think_time=ZeroThinkTimeConfig(),
                    context=RecordedContextConfig(),
                        error_policy="skip-turn",
                    ),
                    warmup=DisabledWarmupPluginConfig(),
                    results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    assert result.summary.total == result.summary.succeeded == 6
    assert result.summary.sessions_started == result.summary.sessions_completed == 3
    assert result.summary.sessions_failed == 0
    report = ReportService(result_db).load_trial(result.trials[0].trial_id)
    assert report.workload_config["error_policy"] == "skip-turn"
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM session_results").fetchone()[0] == 3


@pytest.mark.asyncio
async def test_application_routes_session_request_rate_with_explicit_admission(
    tmp_path: Path, write_jsonl
) -> None:
    source = write_jsonl(
        "rate-sessions.jsonl",
        [
            {
                "id": f"{conversation}-{turn}",
                "conversation_id": conversation,
                "created": 1000 + turn,
                "messages": [{"role": "user", "content": f"{conversation}/{turn}"}],
            }
            for conversation in ("a", "b")
            for turn in range(2)
        ],
    )

    async with _chat_server() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / "session-rate-work",
                    builder={"kind": "conversation-trace"},
                ),
                workload=SessionRequestRateConfig(
                    request_rate=1000,
                    arrival="deterministic",
                    max_active_sessions=2,
                    max_in_flight_requests=2,
                    think_time=ZeroThinkTimeConfig(),
                    session_admission=WeightedReadyVsNewAdmissionConfig(
                        ready_weight=1,
                        new_session_weight=1,
                        seed=42,
                    ),
                ),
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(
                    database=tmp_path / "session-rate.db",
                    reporters=(),
                ),
            )
        )

    assert result.summary.total == result.summary.succeeded == 4
    assert result.summary.sessions_started == result.summary.sessions_completed == 2
    report = ReportService(result.result_db).load_trial(result.trial_id)
    actual = report.diagnostics["actual_active_sessions"]
    assert report.diagnostics["target_active_sessions"] == 2
    assert 0 < actual <= 2
    assert report.diagnostics["online_metrics"]["actual_active_sessions"] == actual
    rendered = (
        ReportService(result.result_db)
        .export(result.trial_id, "html", tmp_path / "session-rate.html")
        .read_text(encoding="utf-8")
    )
    assert "target_active_sessions" in rendered and "actual_active_sessions" in rendered


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "workload",
        "expected_sessions",
        "session_mode",
        "timer_reference_bound",
        "session_reference_bound",
    ),
    (
        pytest.param(
            FixedConcurrencyConfig(concurrency=2),
            0,
            False,
            0,
            0,
            id="fixed-concurrency",
        ),
        pytest.param(
            RequestRateConfig(
                request_rate=1000,
                arrival="deterministic",
                max_in_flight_requests=2,
            ),
            0,
            False,
            1,
            0,
            id="request-rate",
        ),
        pytest.param(
            HistoricalReplayConfig(time_scale=1000, max_in_flight_requests=2),
            0,
            False,
            1,
            0,
            id="historical-replay",
        ),
        pytest.param(
            FixedActiveSessionsConfig(
                active_sessions=2,
                max_in_flight_requests=2,
                think_time=ZeroThinkTimeConfig(),
                context=RecordedContextConfig(),
            ),
            2,
            True,
            2,
            6,
            id="fixed-active-sessions",
        ),
        pytest.param(
            SessionRequestRateConfig(
                request_rate=1000,
                arrival="deterministic",
                max_active_sessions=2,
                max_in_flight_requests=2,
                think_time=ZeroThinkTimeConfig(),
                context=RecordedContextConfig(),
                session_admission=WeightedReadyVsNewAdmissionConfig(
                    ready_weight=1,
                    new_session_weight=1,
                    seed=42,
                ),
            ),
            2,
            True,
            3,
            7,
            id="session-request-rate",
        ),
    ),
)
async def test_all_workload_modes_persist_the_logical_request_contract(
    tmp_path: Path,
    write_jsonl,
    workload,
    expected_sessions: int,
    session_mode: bool,
    timer_reference_bound: int,
    session_reference_bound: int,
) -> None:
    records = (
        [
            {
                "id": f"{conversation}-{turn}",
                "conversation_id": conversation,
                "created": 1000 + conversation_index * 10 + turn,
                "messages": [{"role": "user", "content": f"{conversation}/{turn}"}],
            }
            for conversation_index, conversation in enumerate(("a", "b"))
            for turn in range(2)
        ]
        if session_mode
        else [
            {
                "id": f"request-{index}",
                "created": 1000 + index,
                "messages": [{"role": "user", "content": str(index)}],
            }
            for index in range(4)
        ]
    )
    source = write_jsonl(f"{workload.kind}-contract.jsonl", records)
    result_db = tmp_path / f"{workload.kind}-contract.db"

    async with _chat_server() as base_url:
        result = await run_benchmark(
            EffectiveConfig(
                target=TargetConfig(
                    base_url=base_url,
                    model="m",
                    protocol={"kind": "openai-chat", "stream": False},
                ),
                dataset=DatasetConfig(
                    path=source,
                    adapter={"kind": "openai-messages"},
                    work_dir=tmp_path / f"{workload.kind}-contract-work",
                    builder={
                        "kind": (
                            "conversation-trace" if session_mode else "independent-request"
                        )
                    },
                ),
                selection=SelectionConfigModel(
                    orderer={
                        "kind": (
                            "historical-start-time"
                            if workload.kind == "historical-replay"
                            else "preserve"
                        )
                    },
                ),
                workload=workload,
                warmup=DisabledWarmupPluginConfig(),
                results=ResultsConfig(database=result_db, reporters=()),
            )
        )

    assert (result.summary.total, result.summary.succeeded, result.summary.failed) == (
        4,
        4,
        0,
    )
    assert result.summary.attempts == 4
    assert result.summary.retries == 0
    assert result.summary.sessions_started == expected_sessions
    assert result.summary.sessions_completed == expected_sessions
    with sqlite3.connect(result_db) as connection:
        trial_status, diagnostics_json = connection.execute(
            "SELECT status, diagnostics_json FROM trials WHERE trial_id=?",
            (result.trial_id,),
        ).fetchone()
        logical = connection.execute(
            "SELECT outcome, attempt_count, retry_count FROM logical_requests "
            "WHERE trial_id=? ORDER BY source_request_id",
            (result.trial_id,),
        ).fetchall()
        linked_attempts = connection.execute(
            "SELECT COUNT(*) FROM logical_requests AS logical "
            "JOIN request_results AS attempt "
            "ON attempt.request_id=logical.request_id "
            "AND attempt.attempt_id=logical.terminal_attempt_id "
            "WHERE logical.trial_id=? AND attempt.outcome='success'",
            (result.trial_id,),
        ).fetchone()[0]
        session_rows = connection.execute(
            "SELECT outcome, turns_started, turns_completed FROM session_results "
            "WHERE trial_id=? ORDER BY source_unit_id",
            (result.trial_id,),
        ).fetchall()
        e2e_count = connection.execute(
            "SELECT value FROM metric_points "
            "WHERE trial_id=? AND metric='e2e' AND statistic='count'",
            (result.trial_id,),
        ).fetchone()[0]
        metric_points = connection.execute(
            "SELECT COUNT(*) FROM metric_points WHERE trial_id=?",
            (result.trial_id,),
        ).fetchone()[0]
        manifest = json.loads(
            connection.execute(
                "SELECT manifest_json FROM runs WHERE run_id=?", (result.run_id,)
            ).fetchone()[0]
        )

    assert trial_status == "completed"
    assert logical == [("success", 1, 0)] * 4
    assert linked_attempts == 4
    assert session_rows == [("success", 2, 2)] * expected_sessions
    assert e2e_count == 4
    assert metric_points > 0
    diagnostics = json.loads(diagnostics_json)
    max_in_flight = getattr(workload, "max_in_flight_requests", None) or workload.concurrency
    assert diagnostics["max_attempt_tasks"] <= max_in_flight
    assert diagnostics["max_timer_references"] <= timer_reference_bound
    if session_mode:
        assert 0 < diagnostics["max_session_references"] <= session_reference_bound
    else:
        assert diagnostics["max_session_references"] == 0
    assert diagnostics["remaining_attempt_tasks"] == 0
    assert diagnostics["remaining_timer_references"] == 0
    assert diagnostics["remaining_session_references"] == 0
    scheduling = manifest["scheduling"][result.trial_id]["measured"]
    assert scheduling["scheduling_contract_version"] == "2"
    assert len(scheduling["scheduling_policy_hash"]) == 64
    assert scheduling["bindings"][0]["name"] == workload.kind
