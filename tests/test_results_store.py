from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from perf_benchmark.core.events import (
    RequestCompleted,
    RequestFailed,
    RunPhase,
    SessionCompleted,
    SessionFailed,
    SessionStarted,
)
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.results.reducer import OnlineMetricsReducer
from perf_benchmark.results.store import ResultPersistenceError, SqliteResultStore
from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION
from perf_benchmark.results.quality import MetricCriterion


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
    step = (
        (completed - first) // max(1, completion_tokens - 1)
        if first is not None
        else 0
    )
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
async def test_store_batches_terminal_results_and_preserves_facts(tmp_path: Path) -> None:
    path = tmp_path / "results.db"
    store = SqliteResultStore(path, batch_size=2, flush_interval_s=0.01, queue_size=4)
    store.begin_run("run", effective_config={"target": "test"}, manifest={"v": 1})
    store.begin_trial(
        "trial", "run", workload_kind="fixed-concurrency", config={"n": 2},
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
    assert rows == [
        ("one", "success", one.started_offset_ns, one.first_output_offset_ns, one.completed_offset_ns),
        ("two", "success", two.started_offset_ns, two.first_output_offset_ns, two.completed_offset_ns),
    ]
    assert selection == '{"rank_count":2,"rank_start":0,"selection_id":"selection"}'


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
        status = connection.execute(
            "SELECT status FROM trials WHERE trial_id='trial'"
        ).fetchone()[0]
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
        await publisher.publish(
            "run", "trial", RequestCompleted(result.spec.request_id, result)
        )
    failed = _result("failed", success=False)
    await publisher.publish("run", "trial", RequestFailed("failed", failed))
    await store.close()

    summary = store.finalize_trial("trial", duration_ns=1_000_000_000)
    online = reducer.snapshot()

    assert (summary.total, summary.succeeded, summary.failed) == (4, 3, 1)
    assert online["requests"] == {"total": 4, "succeeded": 3, "failed": 1}
    assert online["metrics"]["ttft_ms"] == {
        "count": summary.ttft.count, "mean": summary.ttft.mean,
        "minimum": summary.ttft.minimum, "maximum": summary.ttft.maximum,
    }
    assert summary.request_throughput == pytest.approx(3.0)
    assert summary.output_token_throughput == pytest.approx(15.0)
    assert summary.ttft.mean == pytest.approx(200.0)
    assert summary.ttft.p50 == pytest.approx(200.0)
    assert summary.ttft.p90 == pytest.approx(280.0)
    assert summary.e2e.p50 == pytest.approx(600.0)
    assert summary.tpot.p50 == pytest.approx(100.0)
    assert summary.mean_input_tokens == pytest.approx(10.0)
    assert summary.mean_output_tokens == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_goodput_and_sla_use_typed_criteria_over_persisted_facts(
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
        await publisher.publish(
            "run", "trial", RequestCompleted(result.spec.request_id, result)
        )
    await store.close()

    summary = store.finalize_trial(
        "trial",
        duration_ns=1_000_000_000,
        goodput_criteria=(
            MetricCriterion("ttft_ms", "<=", 200),
            MetricCriterion("decode_throughput", ">=", 10),
        ),
        sla_criteria=(
            MetricCriterion("request_throughput", ">=", 3),
            MetricCriterion("ttft_p95", "<=", 280),
        ),
        sla_logic="all",
    )

    assert summary.goodput.qualified == 2
    assert summary.goodput.rate == pytest.approx(2.0)
    assert summary.goodput.percentage == pytest.approx(200 / 3)
    assert summary.sla.passed is False
    assert [(item.metric, item.observed, item.passed) for item in summary.sla.checks] == [
        ("request_throughput", 3.0, True),
        ("ttft_p95", 290.0, False),
    ]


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
        await publisher.publish(
            "run", "trial", RequestCompleted(result.spec.request_id, result)
        )
    await store.close()

    with sqlite3.connect(store.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM request_results").fetchone()[0] == 20
    assert store.queue_high_water == 1


@pytest.mark.asyncio
async def test_store_persists_session_lifecycle_and_summary(tmp_path: Path) -> None:
    ticks = iter((0, 10_000_000, 20_000_000, 30_000_000, 50_000_000))
    store = SqliteResultStore(tmp_path / "sessions.db", batch_size=2, flush_interval_s=0.01)
    store.begin_run("run", effective_config={}, manifest={})
    store.begin_trial("trial", "run", workload_kind="fixed-active-sessions", config={})
    await store.start()
    reducer = OnlineMetricsReducer()
    publisher = EventPublisher(
        reducer.feed, critical_sinks=(store.handle_event,),
        monotonic_ns=lambda: next(ticks),
    )

    await publisher.publish("run", "trial", SessionStarted("s1", "unit-1"))
    await publisher.publish("run", "trial", SessionCompleted("s1", 2))
    await publisher.publish("run", "trial", SessionStarted("s2", "unit-2"))
    await publisher.publish("run", "trial", SessionFailed("s2", 1, "failed"))
    await store.close()

    with sqlite3.connect(store.path) as connection:
        rows = connection.execute(
            "SELECT session_id, source_unit_id, outcome, turns_completed "
            "FROM session_results ORDER BY session_id"
        ).fetchall()
    assert rows == [
        ("s1", "unit-1", "success", 2),
        ("s2", "unit-2", "failed", 1),
    ]
    summary = store.finalize_trial("trial", duration_ns=1_000_000_000)
    assert (summary.sessions_started, summary.sessions_completed, summary.sessions_failed) == (2, 1, 1)
    assert summary.session_duration.count == 2
    assert summary.session_duration.minimum == pytest.approx(10.0)
    assert summary.session_duration.maximum == pytest.approx(20.0)
    assert reducer.snapshot()["metrics"]["session_duration_ms"] == {
        "count": 2, "mean": 15.0, "minimum": 10.0, "maximum": 20.0,
    }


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
            VALUES ('preserved-run', 'completed', '{}', '{}');
            """
        )

    SqliteResultStore(path)

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT MAX(version) FROM schema_info").fetchone()[0] == CURRENT_SCHEMA_VERSION
        assert connection.execute("SELECT run_id FROM runs").fetchone()[0] == "preserved-run"
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='session_results'"
        ).fetchone() == ("session_results",)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(trials)")}
        assert "selection_manifest_json" in columns


def test_store_rejects_database_from_newer_schema_version(tmp_path: Path) -> None:
    path = tmp_path / "future.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE schema_info(version INTEGER PRIMARY KEY, applied_at TEXT)"
        )
        connection.execute(
            "INSERT INTO schema_info(version, applied_at) VALUES (?, CURRENT_TIMESTAMP)",
            (CURRENT_SCHEMA_VERSION + 1,),
        )

    with pytest.raises(RuntimeError, match="newer schema"):
        SqliteResultStore(path)
