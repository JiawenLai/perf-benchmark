from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from aiohttp import web
from pydantic import ValidationError

from perf_benchmark.application import _build_controller, run_benchmark
from perf_benchmark.core.events import TrialFailed
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.results.store import ResultPersistenceError
from perf_benchmark.cli import main
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    ArrivalGapApproximationThinkTimeConfig,
    DatasetConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    FixedThinkTimeConfig,
    HistoricalReplayConfig,
    OutputConfig,
    QualityConfig,
    RecordedCompletionGapThinkTimeConfig,
    RecordedContextConfig,
    RequestRateConfig,
    RequestMetricCriterionConfig,
    SamplingConfigModel,
    SessionRequestRateConfig,
    TargetConfig,
    TrialMetricCriterionConfig,
    WeightedReadyVsNewAdmissionConfig,
    ZeroThinkTimeConfig,
    load_effective_config,
)


def _write_config(path: Path, dataset_path: Path, result_path: Path) -> None:
    path.write_text(
        f"""
run_id = "config-run"

[target]
base_url = "http://127.0.0.1:8000"
model = "model-a"
protocol = "openai-chat"
api_key = "secret"
stream = false

[dataset]
path = {str(dataset_path)!r}
format = "jsonl"
adapter = "openai-messages"
builder = "independent"
work_dir = {str(path.parent / 'work')!r}

[sampling]
selector = "all"
orderer = "preserve"

[workload]
kind = "fixed-concurrency"
concurrency = 2

[output]
result_db = {str(result_path)!r}
console = false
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
        overrides=["workload.concurrency=4", "target.stream=true"],
    )

    assert config.workload.kind == "fixed-concurrency"
    assert config.workload.concurrency == 4
    assert config.target.stream is True
    assert config.dataset.path == dataset


def test_redacted_config_never_contains_api_key(tmp_path: Path) -> None:
    config = EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m", api_key="secret"),
        dataset=DatasetConfig(path=tmp_path / "data.jsonl", work_dir=tmp_path / "work"),
        sampling=SamplingConfigModel(),
        workload=FixedConcurrencyConfig(concurrency=1),
        output=OutputConfig(result_db=tmp_path / "result.db", console=False),
    )

    redacted = config.redacted_dict()

    assert redacted["target"]["api_key"] == "**********"
    assert "secret" not in str(redacted)


def test_invalid_fixed_concurrency_is_rejected() -> None:
    with pytest.raises(ValidationError):
        FixedConcurrencyConfig(concurrency=0)


def test_quality_criteria_are_typed_and_metrics_are_unique() -> None:
    quality = QualityConfig(
        goodput=(
            RequestMetricCriterionConfig(
                metric="ttft_ms", operator="<=", threshold=500
            ),
            RequestMetricCriterionConfig(
                metric="decode_throughput", operator=">=", threshold=10
            ),
        ),
        sla=(
            TrialMetricCriterionConfig(
                metric="ttft_p95", operator="<=", threshold=1000
            ),
        ),
    )

    assert quality.sla[0].metric == "ttft_p95"
    with pytest.raises(ValidationError, match="duplicate"):
        QualityConfig(
            goodput=(
                RequestMetricCriterionConfig(
                    metric="ttft_ms", operator="<=", threshold=500
                ),
                RequestMetricCriterionConfig(
                    metric="ttft_ms", operator="<", threshold=1000
                ),
            )
        )


def test_dataset_memory_sub_budgets_must_fit_total_budget(tmp_path: Path) -> None:
    valid = DatasetConfig(
        path=tmp_path / "data.jsonl", work_dir=tmp_path / "work",
        memory_budget_mb=16, ingest_batch_bytes=4 * 1024 * 1024,
        prefetch_bytes=8 * 1024 * 1024,
    )
    assert valid.memory_budget_mb == 16

    with pytest.raises(ValidationError, match="memory budget"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            work_dir=tmp_path / "work",
            memory_budget_mb=16,
            ingest_batch_bytes=4 * 1024 * 1024,
            prefetch_bytes=9 * 1024 * 1024,
        )


def test_dataset_builder_options_cannot_form_meaningless_combinations(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValidationError, match="conversation builder"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            work_dir=tmp_path / "work",
            builder="independent",
            idle_gap_seconds=30,
        )
    with pytest.raises(ValidationError, match="idle_gap_seconds"):
        DatasetConfig(
            path=tmp_path / "data.jsonl",
            work_dir=tmp_path / "work",
            builder="conversation",
            allow_user_key_fallback=True,
        )


def test_session_workload_requires_conversation_units(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="conversation dataset builder"):
        EffectiveConfig(
            target=TargetConfig(base_url="http://localhost", model="m"),
            dataset=DatasetConfig(
                path=tmp_path / "data.jsonl",
                work_dir=tmp_path / "work",
                builder="independent",
            ),
            workload=FixedActiveSessionsConfig(
                active_sessions=1,
                max_in_flight_requests=1,
                think_time=ZeroThinkTimeConfig(),
            ),
            output=OutputConfig(result_db=tmp_path / "results.db"),
        )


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
            "context": {"kind": "append-actual-output"},
        }
    )

    assert isinstance(workload.think_time, FixedThinkTimeConfig)
    assert isinstance(workload.context, AppendActualOutputContextConfig)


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


def test_session_turn_window_routes_into_both_runtime_controllers() -> None:
    fixed = _build_controller(
        FixedActiveSessionsConfig(
            active_sessions=2,
            max_in_flight_requests=2,
            think_time=ZeroThinkTimeConfig(),
            skip_first_turn=True,
            max_request_turns=3,
        )
    )
    session_rate = _build_controller(
        SessionRequestRateConfig(
            request_rate=10,
            max_active_sessions=2,
            max_in_flight_requests=2,
            think_time=ZeroThinkTimeConfig(),
            session_admission=WeightedReadyVsNewAdmissionConfig(
                ready_weight=1,
                new_session_weight=1,
            ),
            skip_first_turn=True,
            max_request_turns=3,
        )
    )

    assert (fixed.skip_first_turn, fixed.max_request_turns) == (True, 3)
    assert (session_rate.skip_first_turn, session_rate.max_request_turns) == (True, 3)


def test_first_turn_warmup_requires_append_actual_context() -> None:
    with pytest.raises(ValidationError, match="append-actual-output"):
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
async def _chat_server():
    async def handler(_request: web.Request):
        return web.json_response(
            {
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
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
async def test_application_runs_end_to_end_without_legacy_code(
    tmp_path: Path, write_jsonl
) -> None:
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
            run_id="end-to-end-run",
            target=TargetConfig(
                base_url=base_url,
                model="m",
                stream=False,
            ),
            dataset=DatasetConfig(path=source, work_dir=tmp_path / "work"),
            sampling=SamplingConfigModel(selector="all", orderer="preserve"),
            workload=FixedConcurrencyConfig(concurrency=2),
            quality=QualityConfig(
                goodput=(
                    RequestMetricCriterionConfig(
                        metric="e2e_ms", operator="<", threshold=0
                    ),
                ),
                sla=(
                    TrialMetricCriterionConfig(
                        metric="request_throughput", operator="<", threshold=0
                    ),
                ),
            ),
            output=OutputConfig(result_db=result_db, console=False),
        )
        result = await run_benchmark(config)

    assert result.run_id == "end-to-end-run"
    assert (result.summary.total, result.summary.succeeded, result.summary.failed) == (5, 5, 0)
    assert result.summary.goodput.qualified == 0
    assert result.summary.sla.passed is False
    assert result.summary.sla.checks[0].metric == "request_throughput"
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "completed"
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 5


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
        raise RuntimeError("client construction failed")

    monkeypatch.setattr("perf_benchmark.application._build_client", fail_client)
    with pytest.raises(RuntimeError, match="client construction failed"):
        await run_benchmark(
            EffectiveConfig(
                run_id="failed-client-run",
                target=TargetConfig(base_url="http://localhost", model="m"),
                dataset=DatasetConfig(path=source, work_dir=tmp_path / "work"),
                workload=FixedConcurrencyConfig(concurrency=1),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "failed"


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
    monkeypatch.setattr("perf_benchmark.results.store._write_batch", fail_write)
    monkeypatch.setattr("perf_benchmark.application.EventPublisher", RecordingPublisher)
    async with _chat_server() as base_url:
        with pytest.raises(ResultPersistenceError, match="disk is full"):
            await asyncio.wait_for(
                run_benchmark(
                    EffectiveConfig(
                        run_id="persistence-failure-run",
                        target=TargetConfig(base_url=base_url, model="m", stream=False),
                        dataset=DatasetConfig(path=source, work_dir=tmp_path / "work"),
                        workload=FixedConcurrencyConfig(concurrency=1),
                        output=OutputConfig(
                            result_db=result_db, console=False,
                            result_batch_size=1, result_queue_size=1,
                        ),
                    )
                ),
                timeout=2,
            )

    with sqlite3.connect(result_db) as connection:
        assert connection.execute("SELECT status FROM runs").fetchone()[0] == "failed"
        assert connection.execute("SELECT status FROM trials").fetchone()[0] == "incomplete_persistence"
    assert isinstance(events[-1].payload, TrialFailed)
    assert events[-1].payload.error_type == "ResultPersistenceError"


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
            run_id=f"run-{workload.kind}",
            target=TargetConfig(base_url=base_url, model="m", stream=False),
            dataset=DatasetConfig(path=source, work_dir=tmp_path / workload.kind),
            sampling=SamplingConfigModel(
                selector="all",
                orderer=(
                    "historical-start-time"
                    if workload.kind == "historical-replay"
                    else "preserve"
                ),
            ),
            workload=workload,
            output=OutputConfig(
                result_db=tmp_path / f"{workload.kind}.db",
                console=False,
            ),
        )

        result = await run_benchmark(config)

    assert result.summary.total == result.summary.succeeded == 3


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
                run_id="session-run",
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(
                    path=source,
                    work_dir=tmp_path / "session-work",
                    builder="conversation",
                ),
                sampling=SamplingConfigModel(selector="all", orderer="preserve"),
                workload=FixedActiveSessionsConfig(
                    active_sessions=2,
                    max_in_flight_requests=2,
                    think_time=ZeroThinkTimeConfig(),
                    context=RecordedContextConfig(),
                ),
                output=OutputConfig(result_db=result_db, console=False),
            )
        )

    assert result.summary.total == result.summary.succeeded == 6
    assert result.summary.sessions_started == result.summary.sessions_completed == 3
    assert result.summary.sessions_failed == 0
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
                run_id="session-rate-run",
                target=TargetConfig(base_url=base_url, model="m", stream=False),
                dataset=DatasetConfig(
                    path=source,
                    work_dir=tmp_path / "session-rate-work",
                    builder="conversation",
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
                output=OutputConfig(
                    result_db=tmp_path / "session-rate.db",
                    console=False,
                ),
            )
        )

    assert result.summary.total == result.summary.succeeded == 4
    assert result.summary.sessions_started == result.summary.sessions_completed == 2
