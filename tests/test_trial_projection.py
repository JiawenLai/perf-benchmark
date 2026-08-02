from __future__ import annotations

import json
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


def _started_trial(
    path: Path, **limits: int | float
) -> tuple[PersistedFactIngestion, TrialProjection]:
    facts = PersistedFactIngestion(ResultDatabase(path), **limits)
    facts.begin_run("run", effective_config={}, manifest={})
    facts.begin_trial("trial", "run", workload_kind="fixed-concurrency", config={})
    return facts, TrialProjection(facts.database)


def test_projection_commits_complete_empty_trial_result(tmp_path: Path) -> None:
    facts, projection = _started_trial(tmp_path / "empty.db")

    summary = projection.project(
        "trial",
        duration_ns=1_000_000_000,
        diagnostics={"projection": "complete"},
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
    )
    assert status == "completed"
    assert json.loads(diagnostics) == {"projection": "complete"}
    assert completed_at is not None
    assert points == [
        ("overall", "admitted", "value", 0.0, "requests", FORMULA_VERSION),
        ("overall", "attempts", "value", 0.0, "attempts", FORMULA_VERSION),
        ("overall", "cached_prompt_throughput", "value", 0.0, "tokens/s", FORMULA_VERSION),
        ("overall", "capacity", "passed", 1.0, "boolean", FORMULA_VERSION),
        ("overall", "decode_throughput", "count", 0.0, "tokens/s", FORMULA_VERSION),
        ("overall", "duration_s", "value", 1.0, "s", FORMULA_VERSION),
        ("overall", "e2e", "count", 0.0, "ms", FORMULA_VERSION),
        ("overall", "expired", "value", 0.0, "requests", FORMULA_VERSION),
        ("overall", "failed", "value", 0.0, "requests", FORMULA_VERSION),
        ("overall", "goodput", "percentage", 0.0, "mixed", FORMULA_VERSION),
        ("overall", "goodput", "qualified", 0.0, "mixed", FORMULA_VERSION),
        ("overall", "goodput", "rate", 0.0, "mixed", FORMULA_VERSION),
        ("overall", "input_token_throughput", "value", 0.0, "tokens/s", FORMULA_VERSION),
        ("overall", "itl", "count", 0.0, "ms", FORMULA_VERSION),
        ("overall", "new_prompt_throughput", "value", 0.0, "tokens/s", FORMULA_VERSION),
        ("overall", "offered", "value", 0.0, "requests", FORMULA_VERSION),
        ("overall", "output_token_throughput", "value", 0.0, "tokens/s", FORMULA_VERSION),
        ("overall", "prefill_throughput", "count", 0.0, "tokens/s", FORMULA_VERSION),
        ("overall", "rejected", "value", 0.0, "requests", FORMULA_VERSION),
        ("overall", "request_throughput", "value", 0.0, "req/s", FORMULA_VERSION),
        ("overall", "retries", "value", 0.0, "attempts", FORMULA_VERSION),
        ("overall", "session_arrival_rate", "value", 0.0, "sessions/s", FORMULA_VERSION),
        ("overall", "session_duration", "count", 0.0, "ms", FORMULA_VERSION),
        ("overall", "session_success_rate", "value", 0.0, "ratio", FORMULA_VERSION),
        ("overall", "sessions_completed", "value", 0.0, "sessions", FORMULA_VERSION),
        ("overall", "sessions_failed", "value", 0.0, "sessions", FORMULA_VERSION),
        ("overall", "sessions_started", "value", 0.0, "sessions", FORMULA_VERSION),
        ("overall", "succeeded", "value", 0.0, "requests", FORMULA_VERSION),
        ("overall", "sweep_guard", "passed", 1.0, "boolean", FORMULA_VERSION),
        ("overall", "total", "value", 0.0, "requests", FORMULA_VERSION),
        ("overall", "total_new_prompt_tokens", "value", 0.0, "tokens", FORMULA_VERSION),
        ("overall", "total_token_throughput", "value", 0.0, "tokens/s", FORMULA_VERSION),
        ("overall", "tpot", "count", 0.0, "ms/token", FORMULA_VERSION),
        ("overall", "ttft", "count", 0.0, "ms", FORMULA_VERSION),
        ("overall", "unmet_permits", "value", 0.0, "permits", FORMULA_VERSION),
    ]


def test_projection_reads_policy_frozen_at_trial_start(tmp_path: Path) -> None:
    facts = PersistedFactIngestion(ResultDatabase(tmp_path / "frozen-policy.db"))
    facts.begin_run("run", effective_config={}, manifest={})
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={},
        projection_policy={
            "capacity": [{"metric": "request_throughput", "operator": ">=", "threshold": 1}]
        },
    )

    summary = TrialProjection(facts.database).project(
        TrialProjectionRequest("trial", 2_000_000_000)
    )

    with facts.database.connect() as connection:
        policy, duration_ns = connection.execute(
            "SELECT projection_policy_json, steady_duration_ns FROM trials WHERE trial_id='trial'"
        ).fetchone()
    assert json.loads(policy)["capacity"][0]["threshold"] == 1
    assert duration_ns == 2_000_000_000
    assert summary.capacity.passed is False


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
        ),
    )

    summary = projection.project("trial", duration_ns=100_000_000_000)

    assert summary.workload_windows == {
        "overall": {
            "rps": 0.03,
            "prompt": 0.6,
            "new_prompt": 0.48,
            "cached_prompt": 0.12,
            "completion": 0.2,
            "total": 0.8,
        },
        "last30s": {
            "rps": 1 / 30,
            "prompt": 1.0,
            "new_prompt": 0.8,
            "cached_prompt": 0.2,
            "completion": 1 / 3,
            "total": 4 / 3,
        },
        "steady": {
            "rps": 0.025,
            "prompt": 0.625,
            "new_prompt": 0.5,
            "cached_prompt": 0.125,
            "completion": 0.1875,
            "total": 0.8125,
        },
    }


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

    windows = projection.project("trial", duration_ns=100_000_000_000).workload_windows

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
        "steady": {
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
        projection.project("trial", duration_ns=(fact_count + 20) * 1_000_000)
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
            "trial",
            duration_ns=1_000_000_000,
            diagnostics={"after": True},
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
