from __future__ import annotations

from result_facts_support import STEADY_POLICY, run_facts, trial_facts
from perf_benchmark.results.facts import SchedulingFacts, SchedulingExecution

import asyncio
import hashlib
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.core.events import (
    AdmissionTerminalOutcome,
    PermitUnmet,
    RequestCancelled,
    RequestAdmissionTerminated,
    RequestCompleted,
    RequestFailed,
    RequestRetried,
    RunPhase,
    QueueSampled,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
    TrialDraining,
)
from perf_benchmark.core.models import ChatInput, Message, MetricName
from perf_benchmark.core.runtime import (
    DrainTimeoutError,
    RequestOutcome,
    RequestResult,
    RequestSpec,
)
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.results.reducer import OnlineMetricsReducer
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.formulas import FORMULA_VERSION, request_metric_samples
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.run_projection import complete_run_projection
from perf_benchmark.results.ingestion import (
    PersistedFactIngestion,
    ResultPersistenceError,
)
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION, SCHEMA_ID
from perf_benchmark.results.models import trial_metric_values

_CONTRACT = json.loads((Path(__file__).parent / "fixtures/events/sqlite_contract.json").read_text())


def _facts(path: Path, **limits) -> PersistedFactIngestion:
    return PersistedFactIngestion(ResultDatabase(path), **limits)


def _projection(facts: PersistedFactIngestion) -> TrialProjection:
    return TrialProjection(facts.database)


def test_scheduling_manifest_rejects_untyped_execution_identity(tmp_path: Path) -> None:
    store = _facts(tmp_path / "scheduling.db")
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )

    with pytest.raises(TypeError, match="SchedulingFacts"):
        store.record_trial_scheduling(
            "trial",
            scheduling_facts="request",  # type: ignore[arg-type]
        )

    store.record_trial_scheduling(
        "trial",
        scheduling_facts=SchedulingFacts(SchedulingExecution.MEASURED, "2", {}),
    )


@pytest.mark.asyncio
async def test_active_sessions_are_time_weighted_not_sample_averaged() -> None:
    ticks = iter((0, 0, 10, 20, 30, 40, 40))
    reducer = OnlineMetricsReducer()
    publisher = EventPublisher(reducer.feed, monotonic_ns=lambda: next(ticks))

    await publisher.publish("run", "trial", SessionStarted("s1", "unit-1"))
    await publisher.publish("run", "trial", SessionStarted("s2", "unit-2"))
    await publisher.publish("run", "trial", QueueSampled(0, 0, 2, 0))
    await publisher.publish("run", "trial", SessionCompleted("s1", 1))
    await publisher.publish("run", "trial", SessionCompleted("s2", 1))
    await publisher.publish("run", "trial", TrialDraining(0))

    snapshot = reducer.snapshot()
    assert snapshot["actual_active_sessions"] == pytest.approx(1.5)
    assert snapshot["metrics"]["active_sessions"]["mean"] == pytest.approx(2.0)


def _result(
    request_id: str,
    *,
    success: bool = True,
    ttft_ms: float = 100,
    e2e_ms: float = 500,
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
) -> RequestResult:
    start = 1_000_000_000
    spec = RequestSpec(
        run_id="run",
        trial_id="trial",
        request_id=request_id,
        attempt_id=f"attempt-{request_id}",
        source_request_id=f"source-{request_id}",
        session_id=None,
        turn_id=None,
        input=ChatInput(messages=(Message("user", "x"),)),
        max_output_tokens=completion_tokens,
    )
    first = start + int(ttft_ms * 1_000_000) if success else None
    completed = start + int(e2e_ms * 1_000_000)
    step = (completed - first) // max(1, completion_tokens - 1) if first is not None else 0
    token_offsets = (
        tuple(first + step * index for index in range(completion_tokens))
        if first is not None
        else ()
    )
    return RequestResult(
        spec=spec,
        outcome=RequestOutcome.SUCCESS if success else RequestOutcome.CLIENT_ERROR,
        scheduled_offset_ns=start - 10,
        started_offset_ns=start,
        first_output_offset_ns=first,
        completed_offset_ns=completed,
        token_offsets_ns=token_offsets,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens if success else 0,
        cached_tokens=2 if success else None,
        error_code=None if success else "failed",
    )


@pytest.mark.asyncio
async def test_retry_is_one_logical_request_with_distinct_attempt_facts(tmp_path: Path) -> None:
    store = _facts(tmp_path / "retry.db", batch_size=10)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-active-sessions", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    publisher = EventPublisher(store.ingest)
    failed = _result("logical", success=False)
    succeeded = _result("logical")
    succeeded = replace(succeeded, spec=replace(succeeded.spec, attempt_id="attempt-logical-retry"))

    await publisher.publish(
        "run", "trial", RequestFailed("logical", failed, logical_terminal=False)
    )
    await publisher.publish("run", "trial", RequestRetried("logical", failed.spec.attempt_id))
    await publisher.publish("run", "trial", RequestCompleted("logical", succeeded))
    await store.close()
    store.record_measured_bounds("trial", 1_000_000_000, 2_000_000_000)

    summary = _projection(store).project(TrialProjectionRequest("trial", 1_000_000_000))
    with sqlite3.connect(store.database.path) as connection:
        attempts = connection.execute(
            "SELECT request_id, attempt_id, outcome FROM request_results ORDER BY rowid"
        ).fetchall()
        logical = connection.execute(
            "SELECT request_id, outcome, terminal_attempt_id, attempt_count, retry_count "
            "FROM logical_requests"
        ).fetchone()

    assert attempts == [
        ("logical", "attempt-logical", "client_error"),
        ("logical", "attempt-logical-retry", "success"),
    ]
    assert logical == ("logical", "success", "attempt-logical-retry", 2, 1)
    assert (summary.total, summary.succeeded, summary.failed) == (1, 1, 0)
    assert (summary.attempts, summary.retries) == (2, 1)
    assert (summary.offered, summary.admitted) == (1, 1)
    assert summary.request_throughput == pytest.approx(1.0)
    assert summary.output_token_throughput == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_rejected_and_expired_requests_are_terminal_without_attempts(tmp_path: Path) -> None:
    store = _facts(tmp_path / "admission.db", batch_size=10)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="request-rate", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    reducer = OnlineMetricsReducer()
    publisher = EventPublisher(reducer.feed, critical_sinks=(store.ingest,))
    for request_id, outcome, reason in (
        ("rejected", AdmissionTerminalOutcome.REJECTED, "admission_limit"),
        ("expired", AdmissionTerminalOutcome.EXPIRED, "trial_boundary"),
    ):
        await publisher.publish(
            "run",
            "trial",
            RequestAdmissionTerminated(request_id, f"source-{request_id}", outcome, reason),
        )
    await publisher.publish("run", "trial", PermitUnmet(123, "max_in_flight"))
    await store.close()

    summary = _projection(store).project(TrialProjectionRequest("trial", 1_000_000_000))
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 0
        outcomes = connection.execute(
            "SELECT request_id, outcome, terminal_reason, attempt_count "
            "FROM logical_requests ORDER BY request_id"
        ).fetchall()

    assert outcomes == [
        ("expired", "expired", "trial_boundary", 0),
        ("rejected", "rejected", "admission_limit", 0),
    ]
    assert (summary.total, summary.rejected, summary.expired, summary.failed) == (2, 1, 1, 0)
    assert (summary.attempts, summary.retries) == (0, 0)
    assert (summary.offered, summary.admitted, summary.unmet_permits) == (2, 0, 1)
    assert reducer.snapshot()["requests"] == {
        "total": 2,
        "offered": 2,
        "admitted": 0,
        "succeeded": 0,
        "failed": 0,
        "rejected": 1,
        "expired": 1,
        "attempts": 0,
        "retries": 0,
    }
    assert reducer.snapshot()["permits"] == {"unmet": 1}
    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT phase, kind, due_offset_ns, reason FROM arrival_facts"
        ).fetchall() == [("steady", "unmet_permit", 123, "max_in_flight")]
        counts = dict(
            connection.execute(
                "SELECT metric, value FROM metric_points "
                "WHERE trial_id='trial' AND window='overall' AND statistic='value' "
                "AND metric IN ('offered','admitted','rejected','expired','attempts',"
                "'retries','unmet_permits')"
            )
        )
    assert counts == {
        "offered": 2.0,
        "admitted": 0.0,
        "rejected": 1.0,
        "expired": 1.0,
        "attempts": 0.0,
        "retries": 0.0,
        "unmet_permits": 1.0,
    }


def test_admission_terminal_event_rejects_arbitrary_outcome() -> None:
    with pytest.raises(TypeError, match="AdmissionTerminalOutcome"):
        RequestAdmissionTerminated("request", "source", "not-an-outcome", "invalid")


def test_decode_throughput_is_reciprocal_tpot_with_first_token_excluded() -> None:
    metrics = dict(request_metric_samples(_result("formula", e2e_ms=500, ttft_ms=100)))

    assert metrics[MetricName.DECODE_THROUGHPUT] == pytest.approx(
        1000 / metrics[MetricName.TPOT_MS]
    )


@pytest.mark.asyncio
async def test_store_batches_terminal_results_and_preserves_facts(tmp_path: Path) -> None:
    path = tmp_path / "results.db"
    store = _facts(path, batch_size=2, flush_interval_s=0.01, queue_size=4)
    store.begin_run("run", effective_config={"target": "test"}, run_facts=run_facts(route={"v": 1}))
    store.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"n": 2},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="selection"),
    )
    await store.start()
    publisher = EventPublisher(store.ingest)

    one = _result("one")
    two = _result("two", ttft_ms=200, e2e_ms=700)
    await publisher.publish("run", "trial", RequestCompleted("one", one))
    await publisher.publish("run", "trial", RequestCompleted("two", two))
    await store.close()

    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT request_id, outcome, started_ns, first_output_ns, completed_ns "
            "FROM request_results ORDER BY request_id"
        ).fetchall()
        selection = connection.execute(
            "SELECT selection_id, measured_rank_start, "
            "measured_rank_count FROM trials WHERE trial_id='trial'"
        ).fetchone()
        columns = {row[1] for row in connection.execute("PRAGMA table_info(request_results)")}
    assert rows == [
        (
            "one",
            "success",
            one.started_offset_ns,
            one.first_output_offset_ns,
            one.completed_offset_ns,
        ),
        (
            "two",
            "success",
            two.started_offset_ns,
            two.first_output_offset_ns,
            two.completed_offset_ns,
        ),
    ]
    assert selection == ("selection", 0, 1)
    assert set(_CONTRACT["request_results_required_columns"]) <= columns


@pytest.mark.asyncio
async def test_token_offsets_are_process_data_and_itl_is_one_list_per_request(
    tmp_path: Path,
) -> None:
    path = tmp_path / "itl.db"
    store = _facts(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    result = _result("request")
    await EventPublisher(store.ingest).publish("run", "trial", RequestCompleted("request", result))
    await store.close()

    with sqlite3.connect(path) as connection:
        offsets, itl = connection.execute(
            "SELECT token_offsets_json, itl_ns_json FROM request_results"
        ).fetchone()
        itl_rows = connection.execute(
            "SELECT COUNT(*) FROM metric_samples WHERE metric='itl_ms'"
        ).fetchone()[0]
    assert json.loads(offsets) == []
    assert json.loads(itl) == [result.token_offsets_ns[1] - result.token_offsets_ns[0]] * 4
    assert itl_rows == 0


@pytest.mark.asyncio
async def test_writer_failure_unblocks_producers_and_marks_incomplete(
    tmp_path: Path,
) -> None:
    store = _facts(tmp_path / "failed.db", batch_size=1, flush_interval_s=1, queue_size=1)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )

    await store.start()
    publisher = EventPublisher(store.ingest)
    await publisher.publish("run", "trial", SessionCompleted("missing", 0))

    with pytest.raises(ResultPersistenceError, match="terminal event has no start") as captured:
        await asyncio.wait_for(store.flush(), timeout=1)
    with pytest.raises(ResultPersistenceError):
        await asyncio.wait_for(
            publisher.publish("run", "trial", RequestCompleted("two", _result("two"))),
            timeout=1,
        )
    with pytest.raises(ResultPersistenceError):
        await store.close()

    store.fail_trial("trial", captured.value)
    with sqlite3.connect(store.database.path) as connection:
        status = connection.execute("SELECT status FROM trials WHERE trial_id='trial'").fetchone()[
            0
        ]
    assert status == "incomplete_persistence"


@pytest.mark.asyncio
async def test_trial_summary_uses_database_percentiles_not_python_result_list(
    tmp_path: Path,
) -> None:
    path = tmp_path / "results.db"
    store = _facts(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    reducer = OnlineMetricsReducer()
    publisher = EventPublisher(reducer.feed, critical_sinks=(store.ingest,))

    for index, ttft in enumerate((100, 200, 300)):
        if index == 2:
            await publisher.change_phase("run", "trial", RunPhase.DRAIN)
        result = _result(str(index), ttft_ms=ttft, e2e_ms=ttft + 400)
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    failed = _result("failed", success=False)
    await publisher.publish("run", "trial", RequestFailed("failed", failed))
    await store.close()
    store.record_measured_bounds("trial", 1_000_000_000, 2_000_000_000)

    summary = _projection(store).project(
        TrialProjectionRequest(
            "trial", 1_000_000_000, {"online_metrics": reducer.snapshot()}
        )
    )
    online = reducer.snapshot()
    actual = {
        "formula_version": online["formula_version"],
        "requests": {
            "total": summary.total,
            "succeeded": summary.succeeded,
            "failed": summary.failed,
        },
        "request_throughput": summary.request_throughput,
        "session_arrival_rate": summary.session_arrival_rate,
        "output_token_throughput": summary.output_token_throughput,
        "mean_input_tokens": summary.mean_input_tokens,
        "mean_output_tokens": summary.mean_output_tokens,
        "ttft_ms": {
            "mean": summary.ttft.mean,
            "p50": summary.ttft.p50,
            "p90": summary.ttft.p90,
        },
        "e2e_ms": {"p50": summary.e2e.p50},
        "tpot_ms": {"p50": summary.tpot.p50},
    }
    expected = json.loads(
        (Path(__file__).parent / "fixtures/events/request_metrics.json").read_text()
    )
    with sqlite3.connect(path) as connection:
        trial_columns = {row[1] for row in connection.execute("PRAGMA table_info(trials)")}
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM metric_samples WHERE trial_id='trial'"
            ).fetchone()[0]
            == 0
        )

    assert actual == expected
    decode = summary.window_metrics["overall"]["decode_throughput"]
    assert decode["hm"] == pytest.approx(1000 / summary.tpot.mean)
    assert decode["twm"] == pytest.approx(
        summary.decode_throughput.mean
    )
    assert summary.token_cache_observable_requests == 3
    assert summary.token_cache_hit_requests == 3
    assert summary.token_cache_observation_rate == pytest.approx(1.0)
    assert summary.token_cache_request_hit_rate == pytest.approx(1.0)
    assert summary.token_cache_token_hit_rate == pytest.approx(0.2)
    assert summary.decode_throughput.trimmed_mean_10pct is not None
    assert "summary_json" not in trial_columns
    assert set(_CONTRACT["trial_report_summary_required_keys"]) == set(
        ReportService(path).load_trial("trial").summary
    )
    assert online["requests"] == {
        "total": 4,
        "offered": 4,
        "admitted": 4,
        "succeeded": 3,
        "failed": 1,
        "rejected": 0,
        "expired": 0,
        "attempts": 4,
        "retries": 0,
    }
    assert online["permits"] == {"unmet": 0}
    assert online["metrics"]["ttft_ms"] == {
        "count": summary.ttft.count,
        "mean": summary.ttft.mean,
        "minimum": summary.ttft.minimum,
        "maximum": summary.ttft.maximum,
    }


@pytest.mark.asyncio
async def test_finalize_persists_metric_points_but_not_summary_projection(tmp_path: Path) -> None:
    path = tmp_path / "metric-points.db"
    store = _facts(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    await EventPublisher(store.ingest).publish(
        "run", "trial", RequestCompleted("request", _result("request"))
    )
    await store.close()
    store.record_measured_bounds("trial", 1_000_000_000, 2_000_000_000)

    _projection(store).project(TrialProjectionRequest("trial", 1_000_000_000))
    with sqlite3.connect(path) as connection:
        trial_columns = {row[1] for row in connection.execute("PRAGMA table_info(trials)")}
        points = connection.execute(
            "SELECT window, metric, statistic, value, formula_version "
            "FROM metric_points WHERE trial_id='trial' ORDER BY window, metric, statistic"
        ).fetchall()
        temporary_samples = connection.execute(
            "SELECT COUNT(*) FROM metric_samples WHERE trial_id='trial'"
        ).fetchone()[0]

    assert "summary_json" not in trial_columns
    assert temporary_samples == 0
    assert ("overall", "workload_rps", "value", 1.0, FORMULA_VERSION) in points
    assert any(
        window == "overall" and metric == "decode_throughput" and statistic == "am"
        for window, metric, statistic, _value, _version in points
    )


@pytest.mark.asyncio
async def test_distribution_mean_can_trim_both_tails(tmp_path: Path) -> None:
    store = _facts(tmp_path / "trimmed.db")
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    publisher = EventPublisher(store.ingest)
    for index, ttft in enumerate((1, 100, 200, 300, 400, 500, 600, 700, 800, 10_000)):
        result = _result(str(index), ttft_ms=ttft, e2e_ms=ttft + 400)
        await publisher.publish("run", "trial", RequestCompleted(str(index), result))
    await store.close()
    store.record_measured_bounds("trial", 1_000_000_000, 12_000_000_000)

    summary = _projection(store).project(TrialProjectionRequest("trial", 1_000_000_000))

    assert summary.ttft.mean == pytest.approx(1360.1)
    assert summary.ttft.trimmed_mean_10pct == pytest.approx(450)


@pytest.mark.asyncio
async def test_goodput_and_quality_criteria_use_typed_facts(
    tmp_path: Path,
) -> None:
    path = tmp_path / "quality.db"
    store = _facts(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={
            "steady": STEADY_POLICY,
            "goodput": [
                {"metric": "ttft_ms", "operator": "<=", "threshold": 200},
                {"metric": "decode_throughput", "operator": ">=", "threshold": 10},
            ],
            "sweep_guard": [
                {
                    "metric": "ttft",
                    "statistic": "p95",
                    "operator": "<=",
                    "threshold": "280ms",
                },
                {
                    "metric": "decode_throughput",
                    "statistic": "am",
                    "operator": ">=",
                    "threshold": 10,
                },
            ],
            "sweep_guard_logic": "all",
        },
        trial_facts=trial_facts(),
    )
    await store.start()
    publisher = EventPublisher(store.ingest)

    for index, ttft in enumerate((100, 200, 300)):
        result = _result(str(index), ttft_ms=ttft, e2e_ms=ttft + 400)
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    await store.close()
    store.record_measured_bounds("trial", 1_000_000_000, 2_000_000_000)

    summary = _projection(store).project(TrialProjectionRequest("trial", 1_000_000_000))

    assert summary.goodput.qualified == 2
    assert summary.goodput.rate == pytest.approx(2.0)
    assert summary.goodput.percentage == pytest.approx(200 / 3)
    assert summary.sweep_guard.passed is False
    assert [
        (item.metric, item.statistic, item.observed, item.passed)
        for item in summary.sweep_guard.checks
    ] == [
            ("ttft", "p95", 300.0, False),
        ("decode_throughput", "am", 10.0, True),
    ]


@pytest.mark.asyncio
async def test_decode_tail_percentiles_use_descending_throughput_order(tmp_path: Path) -> None:
    store = _facts(tmp_path / "decode-tail.db")
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={
            "steady": STEADY_POLICY,
            "sweep_guard": [
                {
                    "metric": "decode_throughput",
                    "statistic": "p90",
                    "operator": ">=",
                    "threshold": 2,
                }
            ]
        },
        trial_facts=trial_facts(),
    )
    await store.start()
    publisher = EventPublisher(store.ingest)
    for throughput in range(1, 11):
        result = _result(
            str(throughput),
            ttft_ms=100,
            e2e_ms=100 + 4000 / throughput,
        )
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    await store.close()
    store.record_measured_bounds("trial", 1_000_000_000, 6_000_000_000)

    summary = _projection(store).project(TrialProjectionRequest("trial", 1_000_000_000))

    check = summary.sweep_guard.checks[0]
    assert check.observed == pytest.approx(summary.decode_throughput.p90)
    assert check.passed is True
    assert trial_metric_values(summary)["decode_throughput.p99"] == pytest.approx(
        summary.decode_throughput.p99
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("fact_count", (20, 2_000))
async def test_store_queue_high_water_is_independent_of_workload_size(
    tmp_path: Path, fact_count: int
) -> None:
    store = _facts(
        tmp_path / f"results-{fact_count}.db",
        batch_size=50,
        flush_interval_s=0.01,
        queue_size=1,
    )
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    publisher = EventPublisher(store.ingest)

    for index in range(fact_count):
        result = _result(str(index))
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    await store.close()

    with sqlite3.connect(store.database.path) as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == fact_count
        )
    assert store.queue_high_water == 1


@pytest.mark.asyncio
async def test_store_persists_session_lifecycle_and_summary(tmp_path: Path) -> None:
    ticks = iter((0, 10_000_000, 20_000_000, 30_000_000, 50_000_000, 60_000_000))
    store = _facts(tmp_path / "sessions.db", batch_size=2, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-active-sessions", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    reducer = OnlineMetricsReducer()
    publisher = EventPublisher(
        reducer.feed,
        critical_sinks=(store.ingest,),
        monotonic_ns=lambda: next(ticks),
    )

    await publisher.publish("run", "trial", SessionStarted("s1", "unit-1"))
    await publisher.publish("run", "trial", SessionCompleted("s1", 2))
    await publisher.publish("run", "trial", SessionStarted("s2", "unit-2"))
    await publisher.publish("run", "trial", SessionFailed("s2", 1, "failed"))
    await publisher.publish("run", "trial", QueueSampled(1, 2, 3, 4))
    await store.close()

    with sqlite3.connect(store.database.path) as connection:
        rows = connection.execute(
            "SELECT session_id, source_unit_id, outcome, turns_started, turns_completed "
            "FROM session_results ORDER BY session_id"
        ).fetchall()
    assert rows == [
        ("s1", "unit-1", "success", 0, 2),
        ("s2", "unit-2", "failed", 0, 1),
    ]
    summary = _projection(store).project(
        TrialProjectionRequest(
            "trial", 1_000_000_000, {"online_metrics": reducer.snapshot()}
        )
    )
    assert (summary.sessions_started, summary.sessions_completed, summary.sessions_failed) == (
        2,
        1,
        1,
    )
    assert summary.session_arrival_rate == pytest.approx(2.0)
    assert summary.session_success_rate == pytest.approx(0.5)
    assert summary.session_duration.count == 2
    assert summary.session_duration.minimum == pytest.approx(10.0)
    assert summary.session_duration.maximum == pytest.approx(20.0)
    assert reducer.snapshot()["metrics"]["session_duration_ms"] == {
        "count": 2,
        "mean": 15.0,
        "minimum": 10.0,
        "maximum": 20.0,
    }
    assert reducer.snapshot()["metrics"]["ready_sessions"] == {
        "count": 1,
        "mean": 2.0,
        "minimum": 2,
        "maximum": 2,
    }
    report = ReportService(store.database.path).load_trial("trial")
    overall = report.summary["window_metrics"]["overall"]
    assert overall["session_arrival_rate"]["value"] == pytest.approx(2.0)
    assert overall["session_success_rate"]["value"] == pytest.approx(0.5)
    assert report.diagnostics["online_metrics"]["metrics"]["ready_sessions"]["maximum"] == 2
    complete_run_projection(store.database, "run")
    html = ReportService(store.database.path).export("trial", "html", tmp_path / "sessions.html")
    rendered = html.read_text(encoding="utf-8")
    assert all(
        field in rendered
        for field in ("Session arrival rate", "Session success rate", "ready_sessions")
    )


@pytest.mark.asyncio
async def test_session_turns_started_deduplicates_retry_attempts(tmp_path: Path) -> None:
    store = _facts(tmp_path / "turns-started.db", batch_size=10)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-active-sessions", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    publisher = EventPublisher(store.ingest)
    await publisher.publish("run", "trial", SessionStarted("session", "unit"))
    for request_id, turn_id in (
        ("attempt-1", "turn-1"),
        ("retry-1", "turn-1"),
        ("attempt-2", "turn-2"),
    ):
        result = _result(request_id)
        result = replace(result, spec=replace(result.spec, session_id="session", turn_id=turn_id))
        await publisher.publish("run", "trial", RequestCompleted(request_id, result))
    await publisher.publish("run", "trial", SessionCompleted("session", 2))
    await store.close()

    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT turns_started, turns_completed FROM session_results"
        ).fetchone() == (2, 2)


@pytest.mark.asyncio
async def test_session_projection_separates_turn_metrics_and_requires_all_expected_turns(
    tmp_path: Path,
) -> None:
    store = _facts(tmp_path / "session-turn-metrics.db", batch_size=20)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="fixed-active-sessions", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    publisher = EventPublisher(store.ingest)

    await publisher.publish("run", "trial", SessionStarted("s1", "unit-1", 2))
    for request_id, turn_id, ttft_ms, cached_tokens in (
        ("s1-first", "unit-1-turn-0", 100, 0),
        ("s1-next", "unit-1-turn-1", 300, 5),
    ):
        result = _result(request_id, ttft_ms=ttft_ms)
        result = replace(
            result,
            spec=replace(result.spec, session_id="s1", turn_id=turn_id),
            cached_tokens=cached_tokens,
        )
        await publisher.publish("run", "trial", RequestCompleted(request_id, result))
    await publisher.publish("run", "trial", SessionCompleted("s1", 2))

    await publisher.publish("run", "trial", SessionStarted("s2", "unit-2", 2))
    result = _result("s2-first", ttft_ms=200)
    result = replace(
        result,
        spec=replace(result.spec, session_id="s2", turn_id="unit-2-turn-0"),
        cached_tokens=None,
    )
    await publisher.publish("run", "trial", RequestCompleted("s2-first", result))
    # A terminal success event cannot turn a partially executed Session into
    # a successful fact when the planned turn count is known.
    await publisher.publish("run", "trial", SessionCompleted("s2", 1))
    await store.close()

    summary = _projection(store).project(TrialProjectionRequest("trial", 2_000_000_000))

    assert summary.session_first_turn_ttft.count == 2
    assert summary.session_first_turn_ttft.mean == pytest.approx(150)
    assert summary.session_subsequent_turn_ttft.count == 1
    assert summary.session_subsequent_turn_ttft.mean == pytest.approx(300)
    assert summary.session_completed_turns_total == 3
    assert summary.session_expected_turns_total == 4
    assert summary.session_incomplete_count == 1
    assert (summary.sessions_completed, summary.sessions_failed) == (1, 1)
    assert summary.session_cache_by_turn == {
        "0": {
            "observable_requests": 1,
            "hit_requests": 0,
            "request_hit_rate": 0.0,
            "cached_tokens": 0,
            "prompt_tokens": 10,
            "token_hit_rate": 0.0,
        },
        "1": {
            "observable_requests": 1,
            "hit_requests": 1,
            "request_hit_rate": 1.0,
            "cached_tokens": 5,
            "prompt_tokens": 10,
            "token_hit_rate": 0.5,
        },
    }

    expected_units = {
        "e2e": "ms",
        "tpot": "ms/token",
        "itl": "ms",
        "input_tokens": "tokens",
        "output_tokens": "tokens",
        "prefill_throughput": "tokens/s",
        "decode_throughput": "tokens/s",
        "session_duration": "ms",
        "session_turns": "turns",
        "session_first_turn_ttft": "ms",
        "session_subsequent_turn_ttft": "ms",
    }
    with store.database.connect() as connection:
        points = connection.execute(
            "SELECT metric,unit,availability,valid_sample_count,expected_sample_count,"
            "missing_sample_count FROM metric_points WHERE trial_id='trial' "
            "AND window='overall' AND statistic='am'"
        ).fetchall()
        session_turn_std = connection.execute(
            "SELECT value,availability,unavailable_reason,valid_sample_count,"
            "expected_sample_count,missing_sample_count FROM metric_points "
            "WHERE trial_id='trial' AND window='overall' AND metric='session_turns' "
            "AND statistic='std'"
        ).fetchone()
    distributions = {
        metric: (unit, availability, valid, expected, missing)
        for metric, unit, availability, valid, expected, missing in points
        if metric in expected_units
    }
    assert set(distributions) == set(expected_units)
    assert {
        metric: (unit, availability)
        for metric, (unit, availability, _valid, _expected, _missing) in distributions.items()
    } == {metric: (unit, "available") for metric, unit in expected_units.items()}
    assert {
        metric: (valid, expected, missing)
        for metric, (_unit, _availability, valid, expected, missing) in distributions.items()
    } == {
        "e2e": (3, 3, 0),
        "tpot": (3, 3, 0),
        "itl": (12, 12, 0),
        "input_tokens": (3, 3, 0),
        "output_tokens": (3, 3, 0),
        "prefill_throughput": (3, 3, 0),
        "decode_throughput": (3, 3, 0),
        "session_duration": (2, 2, 0),
        "session_turns": (1, 1, 0),
        "session_first_turn_ttft": (2, 2, 0),
        "session_subsequent_turn_ttft": (1, 1, 0),
    }
    assert session_turn_std == (None, "unavailable", "insufficient_samples", 1, 1, 0)

    rendered = render_trial_html(ReportService(store.database.path).load_trial("trial"))
    assert all(label in rendered for label in (
        "Input tokens",
        "Output tokens",
        "E2EL",
        "TPOT",
        "ITL",
        "Prefill throughput",
        "Decode throughput",
        "Session duration",
        "Session completed turns",
        "Session first-turn TTFT",
        "Session subsequent-turn TTFT",
        "Total input tokens",
        "Total output tokens",
        "Mean input tokens per request",
        "Mean output tokens per request",
    ))
    assert rendered.count('class="matrix-filter"') == 3
    assert rendered.count('class="table-scroll"') >= 3
    assert 'class="card matrix-section"' in rendered
    assert 'data-search="ttft am overall last 30s drop first 20% steady steady core' in rendered
    assert "input.closest('.matrix-section')" in rendered


def test_store_creates_complete_canonical_schema_from_empty_path(tmp_path: Path) -> None:
    path = tmp_path / "canonical.db"

    ResultDatabase(path)

    with sqlite3.connect(path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        identity = connection.execute("SELECT version, schema_id FROM schema_info").fetchone()
        request_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(request_results)")
        }
        logical_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(logical_requests)")
        }

    assert tables == {
        "arrival_facts",
        "fact_event_ids",
        "fact_wal",
        "logical_requests",
        "metric_points",
        "metric_samples",
        "post_process_executions",
        "request_results",
        "result_outbox",
        "runs",
        "run_artifacts",
        "schema_info",
        "scheduling_facts",
        "session_results",
        "session_lifecycle_facts",
        "session_runtime_facts",
        "trials",
        "trial_windows",
    }
    assert identity == (CURRENT_SCHEMA_VERSION, SCHEMA_ID)
    assert {"attempt_id", "request_id", "itl_ns_json", "phase"} <= request_columns
    assert {"request_id", "terminal_attempt_id", "attempt_count", "retry_count"} <= (
        logical_columns
    )


def test_store_reopens_canonical_schema_idempotently(tmp_path: Path) -> None:
    path = tmp_path / "canonical.db"
    store = _facts(path)
    store.begin_run("preserved-run", effective_config={}, run_facts=run_facts())

    ResultDatabase(path)

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT run_id FROM runs").fetchall() == [("preserved-run",)]
        assert connection.execute("SELECT COUNT(*) FROM schema_info").fetchone() == (1,)


def test_store_initializes_nonzero_empty_sqlite_file_before_enabling_wal(tmp_path: Path) -> None:
    path = tmp_path / "empty-sqlite.db"
    with sqlite3.connect(path) as connection:
        connection.execute("VACUUM")
    assert path.stat().st_size > 0

    ResultDatabase(path)

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version, schema_id FROM schema_info").fetchone() == (
            CURRENT_SCHEMA_VERSION,
            SCHEMA_ID,
        )
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_store_rejects_incompatible_database_without_mutating_it(tmp_path: Path) -> None:
    path = tmp_path / "incompatible.db"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("CREATE TABLE historical_results(id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO historical_results(value) VALUES ('preserve-me')")
        before = connection.execute(
            "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    before_bytes = hashlib.sha256(path.read_bytes()).hexdigest()

    with pytest.raises(RuntimeError, match="incompatible result database"):
        ResultDatabase(path)

    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        after = connection.execute(
            "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
        assert after == before
        assert connection.execute("SELECT value FROM historical_results").fetchall() == [
            ("preserve-me",)
        ]
        assert (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_info'"
            ).fetchone()
            is None
        )
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before_bytes


def test_store_rejects_view_only_database_without_mutating_it(tmp_path: Path) -> None:
    path = tmp_path / "view-only.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE VIEW external_status AS SELECT 'preserve-me' AS value")
        before = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()

    with pytest.raises(RuntimeError, match="incompatible result database"):
        ResultDatabase(path)

    with sqlite3.connect(path) as connection:
        assert (
            connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            ).fetchall()
            == before
        )


def test_drain_timeout_has_distinct_persisted_trial_status(tmp_path: Path) -> None:
    store = _facts(tmp_path / "drain.db")
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="request-rate", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )

    store.fail_trial("trial", DrainTimeoutError(2, 0.5))

    with sqlite3.connect(store.database.path) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials WHERE trial_id='trial'"
        ).fetchone()
    assert status == "drain_timeout"
    assert error == "drain timeout: in_flight=2 timeout_s=0.5"


@pytest.mark.asyncio
async def test_cancelled_request_remains_a_phase_qualified_persisted_fact(tmp_path: Path) -> None:
    store = _facts(tmp_path / "cancelled.db")
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="request-rate", config={}, projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts()
    )
    await store.start()
    result = replace(_result("cancelled"), outcome=RequestOutcome.CANCELLED)
    publisher = EventPublisher(store.ingest, default_phase=RunPhase.DRAIN)

    await publisher.publish("run", "trial", RequestCancelled(result.spec.request_id, result))
    await store.close()

    with sqlite3.connect(store.database.path) as connection:
        assert connection.execute(
            "SELECT outcome, phase FROM request_results WHERE request_id='cancelled'"
        ).fetchone() == ("cancelled", "drain")


@pytest.mark.asyncio
async def test_policy_cancellation_facts_and_metrics_survive_a_retry(tmp_path: Path) -> None:
    store = _facts(tmp_path / "cancel-retry.db", batch_size=1, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, run_facts=run_facts())
    store.begin_trial(
        "trial", "run", workload_kind="request-rate", config={},
        projection_policy={"steady": STEADY_POLICY}, trial_facts=trial_facts(),
    )
    await store.start()
    publisher = EventPublisher(store.ingest, default_phase=RunPhase.STEADY)
    cancelled = replace(
        _result("logical"),
        outcome=RequestOutcome.CANCELLED,
        error_code="response-stream-policy",
        error_message="chunk threshold reached",
        cancellation_trigger="chunk",
        cancellation_chunk_threshold=2,
        cancellation_time_threshold_ns=500_000_000,
        cancellation_observed_chunks=2,
        cancellation_elapsed_ns=100_000_000,
        cancellation_propagation_mode="stream-reset",
    )
    succeeded = replace(
        _result("logical"),
        spec=replace(_result("logical").spec, attempt_id="attempt-logical-retry"),
    )
    await publisher.publish("run", "trial", RequestCancelled("logical", cancelled, False))
    await publisher.publish("run", "trial", RequestCompleted("logical", succeeded))
    await store.close()
    summary = _projection(store).project(TrialProjectionRequest("trial", 2_000_000_000))

    with sqlite3.connect(store.database.path) as connection:
        facts = connection.execute(
            "SELECT outcome, error_code, cancellation_trigger, cancellation_chunk_threshold, "
            "cancellation_time_threshold_ns, cancellation_observed_chunks, "
            "cancellation_elapsed_ns, cancellation_propagation_mode, retry_of_attempt_id "
            "FROM request_results WHERE attempt_id='attempt-logical'"
        ).fetchone()
        retry_parent = connection.execute(
            "SELECT retry_of_attempt_id FROM request_results "
            "WHERE attempt_id='attempt-logical-retry'"
        ).fetchone()[0]
    assert facts == (
        "cancelled", "response-stream-policy", "chunk", 2, 500_000_000,
        2, 100_000_000, "stream-reset", None,
    )
    assert retry_parent == "attempt-logical"
    assert summary.succeeded == 1
    assert summary.cancelled == 0
    assert summary.policy_cancelled == 1
    assert summary.attempts == 2
    assert summary.e2e.count == 1
    assert summary.window_metrics["overall"]["policy_cancelled"]["value"] == 1
    assert summary.window_metrics["overall"]["cancellation_rate"]["value"] == 0


def test_store_rejects_database_with_unknown_schema_identity(tmp_path: Path) -> None:
    path = tmp_path / "future.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE schema_info(version INTEGER PRIMARY KEY, schema_id TEXT, applied_at TEXT)"
        )
        connection.execute(
            "INSERT INTO schema_info(version, schema_id, applied_at) "
            "VALUES (?, 'another-product', CURRENT_TIMESTAMP)",
            (CURRENT_SCHEMA_VERSION,),
        )

    with pytest.raises(RuntimeError, match="incompatible result database"):
        ResultDatabase(path)


def test_store_rejects_canonical_identity_with_changed_column_constraint(
    tmp_path: Path,
) -> None:
    path = tmp_path / "changed-constraint.db"
    ResultDatabase(path)
    with sqlite3.connect(path) as connection:
        create_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='logical_requests'"
        ).fetchone()[0]
        connection.execute("DROP TABLE logical_requests")
        connection.execute(create_sql.replace("request_id TEXT PRIMARY KEY", "request_id TEXT"))

    with pytest.raises(RuntimeError, match="incompatible result database"):
        ResultDatabase(path)


def test_store_rejects_canonical_identity_with_missing_application_index(
    tmp_path: Path,
) -> None:
    path = tmp_path / "changed-index.db"
    ResultDatabase(path)
    with sqlite3.connect(path) as connection:
        connection.execute("DROP INDEX idx_metric_distribution")

    with pytest.raises(RuntimeError, match="incompatible result database"):
        ResultDatabase(path)
