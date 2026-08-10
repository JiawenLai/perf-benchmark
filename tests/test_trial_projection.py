from __future__ import annotations

from result_facts_support import run_facts, trial_facts

import json
import inspect
import sqlite3
import tracemalloc
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.core.events import RequestCompleted
from perf_benchmark.core.models import ChatInput, CriteriaLogic, Message
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.models import (
    CriteriaSummary,
    GoodputSummary,
    MetricDistribution,
    TrialSummary,
)
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.schema import ResultDatabase


def test_projection_contract_has_one_typed_request_shape() -> None:
    parameters = tuple(inspect.signature(TrialProjection.project).parameters.values())

    assert [parameter.name for parameter in parameters] == ["self", "request"]
    assert all(parameter.kind is not inspect.Parameter.VAR_KEYWORD for parameter in parameters)


def _started_trial(
    path: Path, *, config: dict | None = None, workload_kind: str = "fixed-concurrency", **limits: int | float
) -> tuple[PersistedFactIngestion, TrialProjection]:
    facts = PersistedFactIngestion(ResultDatabase(path), **limits)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind=workload_kind,
        config=config or {},
        trial_facts=trial_facts(),
    )
    return facts, TrialProjection(facts.database)


def _insert_attempt(
    connection: sqlite3.Connection,
    *,
    attempt_id: str,
    started_ns: int,
    completed_ns: int,
    outcome: str = "success",
) -> None:
    connection.execute(
        "INSERT INTO request_results("
        "attempt_id, request_id, trial_id, phase, source_request_id, outcome, "
        "scheduled_ns, started_ns, first_output_ns, completed_ns, token_offsets_json, "
        "itl_ns_json, prompt_tokens, completion_tokens, cached_tokens"
        ") VALUES (?, ?, 'trial', 'steady', ?, ?, ?, ?, ?, ?, '[]', '[]', 10, 2, 0)",
        (
            attempt_id,
            attempt_id,
            attempt_id,
            outcome,
            started_ns,
            started_ns,
            started_ns + 1,
            completed_ns,
        ),
    )
    connection.execute(
        "INSERT INTO logical_requests("
        "request_id, trial_id, phase, source_request_id, outcome, terminal_attempt_id, "
        "offered_ns, completed_ns, attempt_count"
        ") VALUES (?, 'trial', 'steady', ?, ?, ?, ?, ?, 1)",
        (attempt_id, attempt_id, outcome, attempt_id, started_ns, completed_ns),
    )


def test_projection_commits_complete_empty_trial_result(tmp_path: Path) -> None:
    facts, projection = _started_trial(tmp_path / "empty.db")

    summary = projection.project(
        TrialProjectionRequest("trial", 1_000_000_000, {"projection": "complete"})
    )

    with sqlite3.connect(facts.database.path) as connection:
        status, diagnostics, completed_at = connection.execute(
            "SELECT status, diagnostics_json, completed_at FROM trials WHERE trial_id='trial'"
        ).fetchone()
        points = connection.execute(
            "SELECT window, metric, statistic, value, unit, formula_version "
            "FROM metric_points WHERE trial_id='trial' ORDER BY window, metric, statistic"
        ).fetchall()

    empty_distribution = MetricDistribution(0, *(None,) * 12)
    passing_quality = CriteriaSummary(True, CriteriaLogic.ALL, ())
    assert summary == TrialSummary(
        total=0,
        succeeded=0,
        failed=0,
        request_throughput=0.0,
        session_arrival_rate=0.0,
        output_token_throughput=0.0,
        mean_input_tokens=None,
        mean_output_tokens=None,
        ttft=empty_distribution,
        e2e=empty_distribution,
        tpot=empty_distribution,
        itl=empty_distribution,
        prefill_throughput=empty_distribution,
        decode_throughput=empty_distribution,
        sessions_started=0,
        sessions_completed=0,
        sessions_failed=0,
        session_success_rate=0.0,
        session_duration=empty_distribution,
        goodput=GoodputSummary(0, 0.0, 0),
        sweep_guard=passing_quality,
        capacity=passing_quality,
        total_prompt_tokens=None,
        total_completion_tokens=None,
        total_cached_tokens=None,
        total_new_prompt_tokens=0,
        input_token_throughput=0.0,
        cached_prompt_throughput=0.0,
        new_prompt_throughput=0.0,
        mean_output_throughput=None,
        total_token_throughput=0.0,
        decode_throughput_harmonic_mean=None,
        avg_decoded_tokens_per_iter=None,
        approx_spec_acceptance_rate=None,
        workload_windows={},
        duration_s=1.0,
        rejected=0,
        expired=0,
        attempts=0,
        retries=0,
        offered=0,
        admitted=0,
        unmet_permits=0,
        overall_successful_concurrency=0.0,
        overall_actual_in_flight_concurrency=0.0,
        overall_actual_active_sessions=0.0,
        underfill_duration_s=0.0,
    )
    assert status == "completed"
    assert json.loads(diagnostics) == {
        "projection": "complete",
        "steady_window": {
            "available": False,
            "policy": "occupancy_v1",
            "reason": "not_applicable",
        },
    }
    assert completed_at is not None
    assert all(point[-1] == FORMULA_VERSION for point in points)
    point_values = {(metric, statistic): value for _, metric, statistic, value, _, _ in points}
    assert point_values[("capacity_qualified", "value")] == 1.0
    assert point_values[("sweep_qualified", "value")] == 1.0
    assert point_values[("steady_state_available", "value")] == 0.0
    assert point_values[("overall_actual_in_flight_concurrency", "value")] == 0.0


def test_projection_reads_policy_frozen_at_trial_start(tmp_path: Path) -> None:
    facts = PersistedFactIngestion(ResultDatabase(tmp_path / "frozen-policy.db"))
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        trial_facts=trial_facts(),
        projection_policy={
            "capacity": [
                {
                    "metric": "ttft",
                    "statistic": "p95",
                    "operator": ">=",
                    "threshold": "1ms",
                }
            ]
        },
    )

    summary = TrialProjection(facts.database).project(
        TrialProjectionRequest("trial", 2_000_000_000)
    )

    with facts.database.connect() as connection:
        policy, duration_ns = connection.execute(
            "SELECT projection_policy_json, steady_duration_ns FROM trials WHERE trial_id='trial'"
        ).fetchone()
    assert json.loads(policy)["capacity"][0]["threshold"] == "1ms"
    assert duration_ns is None
    assert summary.capacity.passed is False
    assert summary.capacity_qualified is True


def test_fixed_concurrency_tail_underfill_stays_overall_but_not_steady(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(
        tmp_path / "occupancy.db", config={"concurrency": 2}
    )
    with facts.database.connect() as connection:
        _insert_attempt(
            connection, attempt_id="long-success", started_ns=0, completed_ns=4_000_000_000
        )
        _insert_attempt(
            connection, attempt_id="short-success", started_ns=0, completed_ns=2_000_000_000
        )
        _insert_attempt(
            connection,
            attempt_id="failed-attempt",
            started_ns=1_000_000_000,
            completed_ns=3_000_000_000,
            outcome="failed",
        )

    summary = projection.project(TrialProjectionRequest("trial", 4_000_000_000))

    assert summary.target_concurrency == 2
    assert summary.max_observed_occupancy == 3
    assert summary.steady_state_available is True
    assert summary.steady_duration_s == 3.0
    assert summary.underfill_duration_s == 1.0
    assert summary.capacity_qualified is True
    assert summary.overall_successful_concurrency == pytest.approx(1.5)
    assert summary.steady_successful_concurrency == pytest.approx(5 / 3)
    assert summary.overall_actual_in_flight_concurrency == pytest.approx(2.0)
    assert summary.steady_actual_in_flight_concurrency == pytest.approx(7 / 3)
    assert "steady" in summary.workload_windows


def test_persisted_measured_bounds_keep_warmup_offset_out_of_projection_zero(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(
        tmp_path / "warmup-offset.db", config={"concurrency": 1}
    )
    facts.record_measured_bounds("trial", 5_000_000_000, 9_000_000_000)
    with facts.database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="measured-after-warmup",
            started_ns=5_000_000_000,
            completed_ns=7_000_000_000,
        )

    summary = projection.project(TrialProjectionRequest("trial", 1))

    assert summary.duration_s == 4.0
    assert summary.request_throughput == pytest.approx(0.25)
    assert summary.overall_successful_concurrency == pytest.approx(0.5)
    assert summary.underfill_duration_s == pytest.approx(2.0)
    with facts.database.connect() as connection:
        assert connection.execute(
            "SELECT measured_start_ns, measured_end_ns FROM trials WHERE trial_id='trial'"
        ).fetchone() == (5_000_000_000, 9_000_000_000)


def test_fixed_concurrency_without_steady_is_not_a_capacity_point(tmp_path: Path) -> None:
    facts = PersistedFactIngestion(ResultDatabase(tmp_path / "no-steady.db"))
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"concurrency": 2},
        trial_facts=trial_facts(),
        projection_policy={
            "capacity": [
                {
                    "metric": "ttft",
                    "statistic": "p95",
                    "operator": ">=",
                    "threshold": "0ms",
                }
            ]
        },
    )
    with facts.database.connect() as connection:
        _insert_attempt(
            connection, attempt_id="first", started_ns=0, completed_ns=2_000_000_000
        )
        _insert_attempt(
            connection,
            attempt_id="second",
            started_ns=2_000_000_000,
            completed_ns=4_000_000_000,
        )

    summary = TrialProjection(facts.database).project(
        TrialProjectionRequest("trial", 4_000_000_000)
    )

    assert summary.steady_state_available is False
    assert summary.capacity_qualified is False
    assert summary.sweep_qualified is False
    assert summary.capacity.passed is False
    assert "steady" not in summary.workload_windows
    assert summary.request_throughput == pytest.approx(0.5)


def test_fixed_concurrency_without_steady_keeps_empty_quality_criteria_passing(
    tmp_path: Path,
) -> None:
    facts = PersistedFactIngestion(ResultDatabase(tmp_path / "no-quality-criteria.db"))
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={"concurrency": 1},
        trial_facts=trial_facts(),
        projection_policy={},
    )
    with facts.database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="only",
            started_ns=0,
            completed_ns=250_000_000,
        )

    summary = TrialProjection(facts.database).project(
        TrialProjectionRequest("trial", 250_000_000)
    )

    assert summary.steady_state_available is False
    assert summary.capacity_qualified is False
    assert summary.sweep_qualified is False
    assert summary.capacity.passed is True
    assert summary.capacity.checks == ()
    assert summary.sweep_guard.passed is True
    assert summary.sweep_guard.checks == ()


def test_fixed_active_sessions_reports_overall_and_steady_occupancy(tmp_path: Path) -> None:
    facts, projection = _started_trial(
        tmp_path / "session-occupancy.db",
        workload_kind="fixed-active-sessions",
        config={"active_sessions": 2},
    )
    with facts.database.connect() as connection:
        connection.executemany(
            "INSERT INTO session_results("
            "session_id, trial_id, phase, source_unit_id, outcome, started_ns, completed_ns"
            ") VALUES (?, 'trial', 'steady', ?, 'success', ?, ?)",
            (
                ("session-long", "source-long", 0, 4_000_000_000),
                ("session-short", "source-short", 0, 2_000_000_000),
            ),
        )

    summary = projection.project(TrialProjectionRequest("trial", 4_000_000_000))

    assert summary.target_active_sessions == 2
    assert summary.steady_state_available is True
    assert summary.overall_actual_active_sessions == pytest.approx(1.5)
    assert summary.steady_actual_active_sessions == pytest.approx(2.0)
    assert summary.underfill_duration_s == 2.0


def _success_result(
    index: int,
    completed_ns: int,
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    cached_tokens: int = 2,
) -> RequestResult:
    started_ns = max(0, completed_ns - 10_000_000_000)
    first_output_ns = started_ns + max(1, (completed_ns - started_ns) // 5)
    request_id = f"request-{index}"
    return RequestResult(
        spec=RequestSpec(
            run_id="run",
            trial_id="trial",
            request_id=request_id,
            attempt_id=f"attempt-{index}",
            source_request_id=f"source-{index}",
            session_id=None,
            turn_id=None,
            input=ChatInput(messages=(Message("user", "test"),)),
            max_output_tokens=completion_tokens,
        ),
        outcome=RequestOutcome.SUCCESS,
        scheduled_offset_ns=started_ns,
        started_offset_ns=started_ns,
        first_output_offset_ns=first_output_ns,
        completed_offset_ns=completed_ns,
        token_offsets_ns=(),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_tokens=cached_tokens,
    )


async def _persist_successes(
    facts: PersistedFactIngestion,
    rows: Iterable[tuple[int, int, int, int]],
) -> None:
    await facts.start()
    publisher = EventPublisher(facts.ingest)
    for index, (completed_ns, prompt_tokens, completion_tokens, cached_tokens) in enumerate(rows):
        result = _success_result(
            index,
            completed_ns,
            prompt_tokens,
            completion_tokens,
            cached_tokens,
        )
        await publisher.publish("run", "trial", RequestCompleted(result.spec.request_id, result))
    await facts.close()


@pytest.mark.asyncio
async def test_projection_preserves_strict_workload_window_boundaries_and_cached_tokens(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(tmp_path / "windows.db")
    await _persist_successes(
        facts,
        (
            (20_000_000_000, 10, 5, 2),
            (70_000_000_000, 20, 5, 4),
            (90_000_000_000, 30, 10, 6),
            (110_000_000_000, 100, 100, 50),
        ),
    )
    facts.record_measured_bounds("trial", 0, 100_000_000_000)

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    assert summary.workload_windows == {
        "overall": {
            "rps": 3 / 100,
            "prompt": 60 / 100,
            "new_prompt": 48 / 100,
            "cached_prompt": 12 / 100,
            "completion": 20 / 100,
            "total": 80 / 100,
        },
        "last30s": {
            "rps": 1 / 30,
            "prompt": 30 / 30,
            "new_prompt": 24 / 30,
            "cached_prompt": 6 / 30,
            "completion": 10 / 30,
            "total": 40 / 30,
        },
        "drop_first_20pct": {
            "rps": 2 / 80,
            "prompt": 50 / 80,
            "new_prompt": 40 / 80,
            "cached_prompt": 10 / 80,
            "completion": 15 / 80,
            "total": 65 / 80,
        },
    }
    assert summary.succeeded == 4
    assert summary.request_throughput == 3 / 100
    assert summary.output_token_throughput == 20 / 100
    assert summary.total_token_throughput == 80 / 100


@pytest.mark.asyncio
async def test_decode_aggregates_and_cache_denominators_are_explicit(tmp_path: Path) -> None:
    facts, projection = _started_trial(tmp_path / "decode-cache.db")
    await facts.start()
    publisher = EventPublisher(facts.ingest)
    rows = (
        _success_result(0, 10_000_000_000, 10, 3, 0),
        _success_result(1, 10_000_000_000, 20, 11, 5),
        replace(_success_result(2, 10_000_000_000, 30, 5, 0), cached_tokens=None),
    )
    for result in rows:
        await publisher.publish(
            "run", "trial", RequestCompleted(result.spec.request_id, result)
        )
    await facts.close()

    summary = projection.project(TrialProjectionRequest("trial", 10_000_000_000))

    assert summary.decode_throughput.mean == pytest.approx((0.25 + 1.25 + 0.5) / 3)
    assert summary.decode_throughput_harmonic_mean == pytest.approx(1000 / ((4000 + 800 + 2000) / 3))
    assert summary.decode_throughput_token_weighted_mean == pytest.approx(15 / 16)
    assert summary.token_cache_observable_requests == 2
    assert summary.token_cache_hit_requests == 1
    assert summary.token_cache_observation_rate == pytest.approx(2 / 3)
    assert summary.token_cache_request_hit_rate == pytest.approx(1 / 2)
    assert summary.token_cache_token_hit_rate == pytest.approx(5 / 30)


@pytest.mark.asyncio
async def test_projection_does_not_infer_speculative_acceptance_from_stream_events(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(tmp_path / "ordinary-stream.db")
    await facts.start()
    result = replace(
        _success_result(0, 10_000_000, 10, 5, 0),
        token_offsets_ns=(2_000_000, 4_000_000, 6_000_000),
    )
    await EventPublisher(facts.ingest).publish(
        "run", "trial", RequestCompleted(result.spec.request_id, result)
    )
    await facts.close()

    summary = projection.project(TrialProjectionRequest("trial", 10_000_000))

    assert summary.avg_decoded_tokens_per_iter is None
    assert summary.approx_spec_acceptance_rate is None


@pytest.mark.asyncio
async def test_projection_sparse_windows_fall_back_to_overall(tmp_path: Path) -> None:
    facts, projection = _started_trial(tmp_path / "sparse.db")
    await _persist_successes(facts, ((20_000_000_000, 10, 5, 2),))

    windows = projection.project(
        TrialProjectionRequest("trial", 100_000_000_000)
    ).workload_windows

    assert windows == {
        "overall": {
            "rps": 0.01,
            "prompt": 0.1,
            "new_prompt": 0.08,
            "cached_prompt": 0.02,
            "completion": 0.05,
            "total": 0.15,
        },
        "last30s": {
            "rps": 0.01,
            "prompt": 0.1,
            "new_prompt": 0.08,
            "cached_prompt": 0.02,
            "completion": 0.05,
            "total": 0.15,
        },
        "drop_first_20pct": {
            "rps": 0.01,
            "prompt": 0.1,
            "new_prompt": 0.08,
            "cached_prompt": 0.02,
            "completion": 0.05,
            "total": 0.15,
        },
    }


async def _projection_peak_bytes(path: Path, fact_count: int) -> int:
    facts, projection = _started_trial(path, batch_size=1_000, queue_size=2_000)
    await _persist_successes(
        facts,
        (((index + 20) * 1_000_000, 10, 5, 2) for index in range(fact_count)),
    )

    tracemalloc.start()
    try:
        projection.project(
            TrialProjectionRequest("trial", (fact_count + 20) * 1_000_000)
        )
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.asyncio
async def test_projection_python_memory_is_bounded_by_successful_fact_count(
    tmp_path: Path,
) -> None:
    small_peak = await _projection_peak_bytes(tmp_path / "small.db", 500)
    large_peak = await _projection_peak_bytes(tmp_path / "large.db", 12_000)

    assert large_peak <= small_peak + 512 * 1024


def test_projection_failure_rolls_back_every_derived_trial_fact(tmp_path: Path) -> None:
    facts, projection = _started_trial(tmp_path / "rollback.db")
    with facts.database.connect() as connection:
        connection.execute(
            "UPDATE trials SET diagnostics_json=? WHERE trial_id='trial'",
            ('{"before":true}',),
        )
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id, scope, scope_id, window, metric, statistic, value, unit, formula_version"
            ") VALUES ('trial', 'trial', '', 'overall', 'sentinel', 'value', 7, 'count', '1')"
        )
        connection.execute(
            "INSERT INTO metric_samples(trial_id, request_id, metric, value, formula_version) "
            "VALUES ('trial', 'request', 'ttft_ms', 1, '1')"
        )
        connection.execute(
            "CREATE TRIGGER fail_projection_completion BEFORE UPDATE OF status ON trials "
            "WHEN NEW.status='completed' "
            "BEGIN SELECT RAISE(ABORT, 'projection completion failed'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="projection completion failed"):
        projection.project(
            TrialProjectionRequest("trial", 1_000_000_000, {"after": True})
        )

    with sqlite3.connect(facts.database.path) as connection:
        trial = connection.execute(
            "SELECT status, diagnostics_json, completed_at, steady_duration_ns "
            "FROM trials WHERE trial_id='trial'"
        ).fetchone()
        points = connection.execute(
            "SELECT metric, value FROM metric_points WHERE trial_id='trial'"
        ).fetchall()
        sample_count = connection.execute(
            "SELECT COUNT(*) FROM metric_samples WHERE trial_id='trial'"
        ).fetchone()[0]

    assert trial == ("running", '{"before":true}', None, None)
    assert points == [("sentinel", 7.0)]
    assert sample_count == 1
