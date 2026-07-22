from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.core.events import (
    RequestCancelled,
    RequestCompleted,
    RequestFailed,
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
from perf_benchmark.results.formulas import request_metric_samples
from perf_benchmark.results.store import ResultPersistenceError, SqliteResultStore
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION
from perf_benchmark.results.quality import MetricCriterion
from perf_benchmark.results.models import trial_metric_values

_CONTRACT = json.loads((Path(__file__).parent / "fixtures/events/sqlite_contract.json").read_text())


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


def test_decode_throughput_is_reciprocal_tpot_with_first_token_excluded() -> None:
    metrics = dict(request_metric_samples(_result("formula", e2e_ms=500, ttft_ms=100)))

    assert metrics[MetricName.DECODE_THROUGHPUT] == pytest.approx(
        1000 / metrics[MetricName.TPOT_MS]
    )


@pytest.mark.asyncio
async def test_store_batches_terminal_results_and_preserves_facts(tmp_path: Path) -> None:
    path = tmp_path / "results.db"
    store = SqliteResultStore(path, batch_size=2, flush_interval_s=0.01, queue_size=4)
    store.begin_run("run", effective_config={"target": "test"}, manifest={"v": 1})
    store.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"n": 2},
        selection={"selection_id": "selection", "rank_start": 0, "rank_count": 2},
    )
    await store.start()
    publisher = EventPublisher(store.handle_event)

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
            "SELECT selection_manifest_json FROM trials WHERE trial_id='trial'"
        ).fetchone()[0]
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
    assert selection == '{"rank_count":2,"rank_start":0,"selection_id":"selection"}'
    assert set(_CONTRACT["request_results_required_columns"]) <= columns


@pytest.mark.asyncio
async def test_token_offsets_are_process_data_and_itl_is_one_list_per_request(
    tmp_path: Path,
) -> None:
    path = tmp_path / "itl.db"
    store = SqliteResultStore(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    await store.start()
    result = _result("request")
    await EventPublisher(store.handle_event).publish(
        "run", "trial", RequestCompleted("request", result)
    )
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
    tmp_path: Path, monkeypatch
) -> None:
    store = SqliteResultStore(
        tmp_path / "failed.db", batch_size=1, flush_interval_s=1, queue_size=1
    )
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})

    def fail_write(_path, _batch):
        raise sqlite3.OperationalError("disk is full")

    monkeypatch.setattr("perf_benchmark.results.store._write_batch", fail_write)
    await store.start()
    publisher = EventPublisher(store.handle_event)
    await publisher.publish("run", "trial", RequestCompleted("one", _result("one")))

    with pytest.raises(ResultPersistenceError, match="disk is full") as captured:
        await asyncio.wait_for(asyncio.shield(store.worker), timeout=1)
    with pytest.raises(ResultPersistenceError):
        await asyncio.wait_for(
            publisher.publish("run", "trial", RequestCompleted("two", _result("two"))),
            timeout=1,
        )
    with pytest.raises(ResultPersistenceError):
        await store.close()

    store.fail_trial("trial", captured.value)
    with sqlite3.connect(store.path) as connection:
        status = connection.execute("SELECT status FROM trials WHERE trial_id='trial'").fetchone()[
            0
        ]
    assert status == "incomplete_persistence"


@pytest.mark.asyncio
async def test_trial_summary_uses_database_percentiles_not_python_result_list(
    tmp_path: Path,
) -> None:
    path = tmp_path / "results.db"
    store = SqliteResultStore(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    await store.start()
    reducer = OnlineMetricsReducer()
    publisher = EventPublisher(reducer.feed, critical_sinks=(store.handle_event,))

    for index, ttft in enumerate((100, 200, 300)):
        if index == 2:
            await publisher.change_phase("run", "trial", RunPhase.DRAIN)
        result = _result(str(index), ttft_ms=ttft, e2e_ms=ttft + 400)
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    failed = _result("failed", success=False)
    await publisher.publish("run", "trial", RequestFailed("failed", failed))
    await store.close()

    summary = store.finalize_trial(
        "trial",
        duration_ns=1_000_000_000,
        diagnostics={"online_metrics": reducer.snapshot()},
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
        trial_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(trials)")
        }
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM metric_samples WHERE trial_id='trial'"
            ).fetchone()[0]
            == 0
        )

    assert actual == expected
    assert summary.decode_throughput_harmonic_mean == pytest.approx(1000 / summary.tpot.mean)
    assert summary.decode_throughput.trimmed_mean_10pct is not None
    assert "summary_json" not in trial_columns
    assert set(_CONTRACT["trial_summary_required_keys"]) <= set(
        ReportService(path).load_trial("trial").summary
    )
    assert online["requests"] == {"total": 4, "succeeded": 3, "failed": 1}
    assert online["metrics"]["ttft_ms"] == {
        "count": summary.ttft.count,
        "mean": summary.ttft.mean,
        "minimum": summary.ttft.minimum,
        "maximum": summary.ttft.maximum,
    }


@pytest.mark.asyncio
async def test_finalize_persists_metric_points_but_not_summary_projection(tmp_path: Path) -> None:
    path = tmp_path / "metric-points.db"
    store = SqliteResultStore(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    await store.start()
    await EventPublisher(store.handle_event).publish(
        "run", "trial", RequestCompleted("request", _result("request"))
    )
    await store.close()

    store.finalize_trial("trial", duration_ns=1_000_000_000)
    with sqlite3.connect(path) as connection:
        trial_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(trials)")
        }
        points = connection.execute(
            "SELECT window, metric, statistic, value, formula_version "
            "FROM metric_points WHERE trial_id='trial' ORDER BY window, metric, statistic"
        ).fetchall()
        temporary_samples = connection.execute(
            "SELECT COUNT(*) FROM metric_samples WHERE trial_id='trial'"
        ).fetchone()[0]

    assert "summary_json" not in trial_columns
    assert temporary_samples == 0
    assert ("overall", "request_throughput", "value", 1.0, "1") in points
    assert any(
        window == "overall" and metric == "decode_throughput" and statistic == "mean"
        for window, metric, statistic, _value, _version in points
    )


@pytest.mark.asyncio
async def test_distribution_mean_can_trim_both_tails(tmp_path: Path) -> None:
    store = SqliteResultStore(tmp_path / "trimmed.db")
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    await store.start()
    publisher = EventPublisher(store.handle_event)
    for index, ttft in enumerate((1, 100, 200, 300, 400, 500, 600, 700, 800, 10_000)):
        result = _result(str(index), ttft_ms=ttft, e2e_ms=ttft + 400)
        await publisher.publish("run", "trial", RequestCompleted(str(index), result))
    await store.close()

    summary = store.finalize_trial("trial", duration_ns=1_000_000_000)

    assert summary.ttft.mean == pytest.approx(1360.1)
    assert summary.ttft.trimmed_mean_10pct == pytest.approx(450)


@pytest.mark.asyncio
async def test_goodput_and_quality_criteria_use_typed_facts(
    tmp_path: Path,
) -> None:
    path = tmp_path / "quality.db"
    store = SqliteResultStore(path, batch_size=10, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    await store.start()
    publisher = EventPublisher(store.handle_event)

    for index, ttft in enumerate((100, 200, 300)):
        result = _result(str(index), ttft_ms=ttft, e2e_ms=ttft + 400)
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    await store.close()

    summary = store.finalize_trial(
        "trial",
        duration_ns=1_000_000_000,
        goodput_criteria=(
            MetricCriterion("ttft_ms", "<=", 200),
            MetricCriterion("decode_throughput", ">=", 10),
        ),
        sweep_guard_criteria=(
            MetricCriterion("request_throughput", ">=", 3),
            MetricCriterion("ttft_p95", "<=", 280),
            MetricCriterion("decode_throughput_mean", ">=", 10),
        ),
        sweep_guard_logic="all",
    )

    assert summary.goodput.qualified == 2
    assert summary.goodput.rate == pytest.approx(2.0)
    assert summary.goodput.percentage == pytest.approx(200 / 3)
    assert summary.sweep_guard.passed is False
    assert [(item.metric, item.observed, item.passed) for item in summary.sweep_guard.checks] == [
        ("request_throughput", 3.0, True),
        ("ttft_p95", 290.0, False),
        ("decode_throughput_mean", 10.0, True),
    ]


@pytest.mark.asyncio
async def test_decode_tail_percentiles_use_descending_throughput_order(tmp_path: Path) -> None:
    store = SqliteResultStore(tmp_path / "decode-tail.db")
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    await store.start()
    publisher = EventPublisher(store.handle_event)
    for throughput in range(1, 11):
        result = _result(
            str(throughput),
            ttft_ms=100,
            e2e_ms=100 + 4000 / throughput,
        )
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    await store.close()

    summary = store.finalize_trial(
        "trial",
        duration_ns=1_000_000_000,
        sweep_guard_criteria=(MetricCriterion("decode_throughput_p90", ">=", 2),),
    )

    check = summary.sweep_guard.checks[0]
    assert check.observed == pytest.approx(summary.decode_throughput.p10)
    assert check.passed is False
    assert trial_metric_values(summary)["decode_throughput_p99"] == pytest.approx(
        summary.decode_throughput.p1
    )


@pytest.mark.asyncio
async def test_store_applies_backpressure_instead_of_dropping_results(
    tmp_path: Path,
) -> None:
    store = SqliteResultStore(
        tmp_path / "results.db",
        batch_size=50,
        flush_interval_s=0.01,
        queue_size=1,
    )
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    await store.start()
    publisher = EventPublisher(store.handle_event)

    for index in range(20):
        result = _result(str(index))
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    await store.close()

    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 20
    assert store.queue_high_water == 1


@pytest.mark.asyncio
async def test_store_persists_session_lifecycle_and_summary(tmp_path: Path) -> None:
    ticks = iter((0, 10_000_000, 20_000_000, 30_000_000, 50_000_000, 60_000_000))
    store = SqliteResultStore(tmp_path / "sessions.db", batch_size=2, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-active-sessions", config={})
    await store.start()
    reducer = OnlineMetricsReducer()
    publisher = EventPublisher(
        reducer.feed,
        critical_sinks=(store.handle_event,),
        monotonic_ns=lambda: next(ticks),
    )

    await publisher.publish("run", "trial", SessionStarted("s1", "unit-1"))
    await publisher.publish("run", "trial", SessionCompleted("s1", 2))
    await publisher.publish("run", "trial", SessionStarted("s2", "unit-2"))
    await publisher.publish("run", "trial", SessionFailed("s2", 1, "failed"))
    await publisher.publish("run", "trial", QueueSampled(1, 2, 3, 4))
    await store.close()

    with sqlite3.connect(store.path) as connection:
        rows = connection.execute(
            "SELECT session_id, source_unit_id, outcome, turns_started, turns_completed "
            "FROM session_results ORDER BY session_id"
        ).fetchall()
    assert rows == [
        ("s1", "unit-1", "success", 0, 2),
        ("s2", "unit-2", "failed", 0, 1),
    ]
    summary = store.finalize_trial(
        "trial",
        duration_ns=1_000_000_000,
        diagnostics={"online_metrics": reducer.snapshot()},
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
    report = ReportService(store.path).load_trial("trial")
    assert report.summary["session_arrival_rate"] == pytest.approx(2.0)
    assert report.summary["session_success_rate"] == pytest.approx(0.5)
    assert report.diagnostics["online_metrics"]["metrics"]["ready_sessions"]["maximum"] == 2
    html = ReportService(store.path).export("trial", "html", tmp_path / "sessions.html")
    rendered = html.read_text(encoding="utf-8")
    assert all(
        field in rendered
        for field in ("session_arrival_rate", "session_success_rate", "ready_sessions")
    )


@pytest.mark.asyncio
async def test_session_turns_started_deduplicates_retry_attempts(tmp_path: Path) -> None:
    store = SqliteResultStore(tmp_path / "turns-started.db", batch_size=10)
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-active-sessions", config={})
    await store.start()
    publisher = EventPublisher(store.handle_event)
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

    with sqlite3.connect(store.path) as connection:
        assert connection.execute(
            "SELECT turns_started, turns_completed FROM session_results"
        ).fetchone() == (2, 2)


def test_store_migrates_v1_database_without_losing_run_facts(tmp_path: Path) -> None:
    path = tmp_path / "legacy-v1.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_info (
              version INTEGER PRIMARY KEY,
              applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO schema_info(version) VALUES (1);
            CREATE TABLE runs (
              run_id TEXT PRIMARY KEY,
              status TEXT NOT NULL,
              effective_config_json TEXT NOT NULL,
              manifest_json TEXT NOT NULL,
              started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              completed_at TEXT,
              error TEXT
            );
            INSERT INTO runs(run_id, status, effective_config_json, manifest_json)
            VALUES ('preserved-run', 'completed', '{"metadata":{"owner":"qa"}}', '{}');
            """
        )

    SqliteResultStore(path)

    with sqlite3.connect(path) as connection:
        assert (
            connection.execute("SELECT MAX(version) FROM schema_info").fetchone()[0]
            == CURRENT_SCHEMA_VERSION
        )
        assert connection.execute("SELECT run_id FROM runs").fetchone()[0] == "preserved-run"
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='session_results'"
        ).fetchone() == ("session_results",)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(trials)")}
        assert "selection_manifest_json" in columns
        session_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(session_results)")
        }
        assert "turns_started" in session_columns


def test_drain_timeout_has_distinct_persisted_trial_status(tmp_path: Path) -> None:
    store = SqliteResultStore(tmp_path / "drain.db")
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="request-rate", config={})

    store.fail_trial("trial", DrainTimeoutError(2, 0.5))

    with sqlite3.connect(store.path) as connection:
        status, error = connection.execute(
            "SELECT status, error FROM trials WHERE trial_id='trial'"
        ).fetchone()
    assert status == "drain_timeout"
    assert "2 requests in flight" in error


@pytest.mark.asyncio
async def test_cancelled_request_remains_a_phase_qualified_persisted_fact(tmp_path: Path) -> None:
    store = SqliteResultStore(tmp_path / "cancelled.db")
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="request-rate", config={})
    await store.start()
    result = replace(_result("cancelled"), outcome=RequestOutcome.CANCELLED)
    publisher = EventPublisher(store.handle_event, default_phase=RunPhase.DRAIN)

    await publisher.publish("run", "trial", RequestCancelled(result.spec.request_id, result))
    await store.close()

    with sqlite3.connect(store.path) as connection:
        assert connection.execute(
            "SELECT outcome, phase FROM request_results WHERE request_id='cancelled'"
        ).fetchone() == ("cancelled", "drain")


def test_store_rejects_database_from_newer_schema_version(tmp_path: Path) -> None:
    path = tmp_path / "future.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE schema_info(version INTEGER PRIMARY KEY, applied_at TEXT)")
        connection.execute(
            "INSERT INTO schema_info(version, applied_at) VALUES (?, CURRENT_TIMESTAMP)",
            (CURRENT_SCHEMA_VERSION + 1,),
        )

    with pytest.raises(RuntimeError, match="newer schema"):
        SqliteResultStore(path)
