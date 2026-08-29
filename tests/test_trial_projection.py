from __future__ import annotations

from result_facts_support import run_facts, trial_facts

import csv
import json
import inspect
import sqlite3
import tracemalloc
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import pytest

from perf_benchmark.core.events import RequestCompleted
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.core.runtime import RequestOutcome, RequestResult, RequestSpec
from perf_benchmark.engine.support.events import EventPublisher
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.reports import ReportQueryService
from perf_benchmark.results.schema import ResultDatabase


_STEADY_POLICY = {
    "name": "fixed_target_occupancy",
    "min_ratio": 0.9,
    "min_duration_s": 1.0,
}


def test_projection_contract_has_one_typed_request_shape() -> None:
    parameters = tuple(inspect.signature(TrialProjection.project).parameters.values())

    assert [parameter.name for parameter in parameters] == ["self", "request"]
    assert all(parameter.kind is not inspect.Parameter.VAR_KEYWORD for parameter in parameters)


@pytest.mark.parametrize(
    "policy",
    (
        {},
        {"steady": {}},
        {"steady": {"name": "other"}},
        {
            "steady": {
                "name": "fixed_target_occupancy",
                "min_ratio": 2,
                "min_duration_s": 1,
            }
        },
    ),
)
def test_trial_rejects_missing_or_invalid_steady_policy(tmp_path: Path, policy) -> None:
    facts = PersistedFactIngestion(ResultDatabase(tmp_path / "invalid-policy.db"))
    facts.begin_run("run", effective_config={}, run_facts=run_facts())

    with pytest.raises(ValueError):
        facts.begin_trial(
            "trial",
            "run",
            workload_kind="fixed-concurrency",
            config={},
            trial_facts=trial_facts(),
            projection_policy=policy,
        )


def _started_trial(
    path: Path,
    *,
    config: dict | None = None,
    workload_kind: str = "fixed-concurrency",
    projection_policy: dict | None = None,
    **limits: int | float,
) -> tuple[PersistedFactIngestion, TrialProjection]:
    facts = PersistedFactIngestion(ResultDatabase(path), **limits)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind=workload_kind,
        config=config or {},
        trial_facts=trial_facts(),
        projection_policy=projection_policy or {"steady": _STEADY_POLICY},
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


def _workload_values(summary) -> dict[str, dict[str, float | None] | None]:
    names = ("rps", "prompt", "new_prompt", "cached_prompt", "completion", "total")
    windows = {}
    for window, metrics in summary.window_metrics.items():
        if not summary.window_metadata[window]["available"]:
            continue
        values = {name: metrics[f"workload_{name}"]["value"] for name in names}
        windows[window] = values if any(value is not None for value in values.values()) else None
    return windows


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

    assert (summary.total, summary.succeeded, summary.failed) == (0, 0, 0)
    assert summary.ttft.count == 0
    assert tuple(summary.window_metrics) == (
        "overall", "last30s", "drop_first_20pct", "steady_occupancy", "steady_strip_10pct"
    )
    assert summary.window_metrics["overall"]["ttft"]["am"] is None
    assert summary.window_metadata["steady_occupancy"] == {
        "start_ns": None,
        "end_ns": None,
        "duration_ns": None,
        "available": False,
        "unavailable_reason": "signal_not_applicable",
    }
    assert status == "completed"
    assert json.loads(diagnostics) == {
        "projection": "complete",
        "steady_window": {
            "available": False,
            "policy": "fixed_target_occupancy",
            "signal": None,
            "reason": "signal_not_applicable",
        },
    }
    assert completed_at is not None
    assert all(point[-1] == FORMULA_VERSION for point in points)
    point_values = {
        (metric, statistic): value
        for window, metric, statistic, value, _, _ in points
        if window == "overall"
    }
    assert point_values[("capacity_qualified", "value")] == 1.0
    assert point_values[("sweep_qualified", "value")] == 1.0
    assert point_values[("steady_state_available", "value")] == 0.0
    assert point_values[("actual_in_flight_concurrency", "value")] == 0.0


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
            "steady": _STEADY_POLICY,
            "goodput": [
                {
                    "metric": "ttft_ms",
                    "operator": "<=",
                    "threshold": 1,
                }
            ],
        },
    )

    summary = TrialProjection(facts.database).project(
        TrialProjectionRequest("trial", 2_000_000_000)
    )

    with facts.database.connect() as connection:
        policy, duration_ns = connection.execute(
            "SELECT projection_policy_json, steady_duration_ns FROM trials WHERE trial_id='trial'"
        ).fetchone()
    assert json.loads(policy)["goodput"][0]["threshold"] == 1
    assert duration_ns is None
    assert summary.capacity_qualified is True


def test_open_loop_request_rate_has_no_steady_window(tmp_path: Path) -> None:
    facts, projection = _started_trial(
        tmp_path / "request-rate-no-steady.db",
        workload_kind="request-rate",
        config={"request_rate": 10.0, "max_in_flight_requests": 2},
    )
    with facts.database.connect() as connection:
        _insert_attempt(
            connection, attempt_id="a", started_ns=0, completed_ns=2_000_000_000
        )
        _insert_attempt(
            connection, attempt_id="b", started_ns=0, completed_ns=2_000_000_000
        )

    summary = projection.project(TrialProjectionRequest("trial", 2_000_000_000))

    assert summary.steady_state_available is False
    assert summary.window_metadata["steady_occupancy"]["unavailable_reason"] == (
        "signal_not_applicable"
    )
    assert summary.sweep_qualified is True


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
    assert summary.overall_actual_active_sessions is None
    assert summary.steady_actual_active_sessions is None
    assert summary.window_metrics["steady_occupancy"]["workload_rps"]["value"] is not None
    assert summary.window_metadata["steady_occupancy"] == {
        "start_ns": 0,
        "end_ns": 3_000_000_000,
        "duration_ns": 3_000_000_000,
        "available": True,
        "unavailable_reason": None,
    }
    assert summary.window_metadata["steady_strip_10pct"] == {
        "start_ns": 300_000_000,
        "end_ns": 2_700_000_000,
        "duration_ns": 2_400_000_000,
        "available": True,
        "unavailable_reason": None,
    }
    assert summary.window_metrics["steady_occupancy"]["ttft"]["n"] == 1
    assert summary.window_metrics["steady_strip_10pct"]["ttft"]["n"] == 0
    with facts.database.connect() as connection:
        windows = connection.execute(
            "SELECT window,start_ns,end_ns,duration_ns,available,unavailable_reason,"
            "formula_version FROM trial_windows WHERE trial_id='trial' "
            "AND window IN ('steady_occupancy','steady_strip_10pct') ORDER BY window"
        ).fetchall()
        inapplicable = connection.execute(
            "SELECT metric FROM metric_points WHERE trial_id='trial' "
            "AND metric IN ('target_active_sessions','actual_active_sessions')"
        ).fetchall()
    assert windows == [
        ("steady_occupancy", 0, 3_000_000_000, 3_000_000_000, 1, None, FORMULA_VERSION),
        (
            "steady_strip_10pct",
            300_000_000,
            2_700_000_000,
            2_400_000_000,
            1,
            None,
            FORMULA_VERSION,
        ),
    ]
    assert inapplicable == []
    html = render_trial_html(ReportQueryService(facts.database.path).load_trial("trial"))
    assert (
        "<th>Overall</th><th>Last 30s</th><th>Drop first 20%</th>"
        "<th>Steady occupancy</th><th>Steady strip 10%</th>"
    ) in html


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
        projection_policy={"steady": _STEADY_POLICY},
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
    assert summary.window_metrics["steady_occupancy"]["workload_rps"]["value"] is None
    assert summary.request_throughput == pytest.approx(0.5)
    assert summary.window_metadata["steady_occupancy"]["unavailable_reason"] == "target_not_reached"
    assert summary.window_metadata["steady_strip_10pct"]["unavailable_reason"] == "target_not_reached"
    with facts.database.connect() as connection:
        assert connection.execute(
            "SELECT window,unavailable_reason FROM trial_windows WHERE trial_id='trial' "
            "AND window IN ('steady_occupancy','steady_strip_10pct') ORDER BY window"
        ).fetchall() == [
            ("steady_occupancy", "target_not_reached"),
            ("steady_strip_10pct", "target_not_reached"),
        ]
        unavailable_points = connection.execute(
            "SELECT window,value,availability,unavailable_reason,valid_sample_count,"
            "expected_sample_count,missing_sample_count FROM metric_points "
            "WHERE trial_id='trial' AND window IN ('steady_occupancy','steady_strip_10pct')"
        ).fetchall()
        assert unavailable_points
        assert all(
            row[1:] == (None, "unavailable", "target_not_reached", 0, 0, 0)
            for row in unavailable_points
        )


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
        projection_policy={"steady": _STEADY_POLICY},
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
    assert summary.window_metadata["steady_occupancy"]["unavailable_reason"] == "steady_too_short"
    assert summary.window_metadata["steady_strip_10pct"]["unavailable_reason"] == "steady_too_short"


def test_invalid_steady_strip_10pct_bounds_are_explicitly_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    facts, projection = _started_trial(
        tmp_path / "invalid-steady-core.db", config={"concurrency": 1}
    )
    facts.record_measured_bounds("trial", 0, 100_000_000_000)
    monkeypatch.setattr(
        "perf_benchmark.results.projection.occupancy.project",
        lambda *_args, **_kwargs: {
            "bounds_ns": (10_000_000_000, 20_000_000_000),
            "maximum": 1,
            "threshold": 1,
            "underfill_ns": 0,
            "target_concurrency": 1,
            "target_active_sessions": None,
            "diagnostics": {
                "policy": "fixed_target_occupancy",
                "signal": "in_flight_requests",
                "available": True,
                "reason": None,
            },
        },
    )
    monkeypatch.setattr(
        "perf_benchmark.results.projection.measurement_window_bounds",
        lambda measured, steady: {
            "overall": measured,
            "last30s": (70_000_000_000, 100_000_000_000),
            "drop_first_20pct": (20_000_000_000, 100_000_000_000),
            "steady_occupancy": steady,
            "steady_strip_10pct": None,
        },
    )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    assert summary.window_metadata["steady_occupancy"] == {
        "start_ns": 10_000_000_000,
        "end_ns": 20_000_000_000,
        "duration_ns": 10_000_000_000,
        "available": True,
        "unavailable_reason": None,
    }
    assert summary.window_metadata["steady_strip_10pct"] == {
        "start_ns": None,
        "end_ns": None,
        "duration_ns": None,
        "available": False,
        "unavailable_reason": "steady_strip_10pct_invalid",
    }
    with facts.database.connect() as connection:
        assert connection.execute(
            "SELECT window,available,unavailable_reason FROM trial_windows "
            "WHERE trial_id='trial' AND window IN ('steady_occupancy','steady_strip_10pct') ORDER BY window"
        ).fetchall() == [
            ("steady_occupancy", 1, None),
            ("steady_strip_10pct", 0, "steady_strip_10pct_invalid"),
        ]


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


def test_window_concurrency_clips_request_attempt_and_session_intervals(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(
        tmp_path / "window-concurrency.db",
        workload_kind="fixed-active-sessions",
        config={"active_sessions": 2},
    )
    facts.record_measured_bounds("trial", 0, 100_000_000_000)
    with facts.database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="successful-crossing",
            started_ns=55_000_000_000,
            completed_ns=75_000_000_000,
        )
        _insert_attempt(
            connection,
            attempt_id="failed-crossing",
            started_ns=68_000_000_000,
            completed_ns=98_000_000_000,
            outcome="failed",
        )
        connection.execute(
            "UPDATE logical_requests SET offered_ns=50_000_000_000 "
            "WHERE request_id='successful-crossing'"
        )
        connection.executemany(
            "INSERT INTO session_results("
            "session_id, trial_id, phase, source_unit_id, outcome, started_ns, completed_ns"
            ") VALUES (?, 'trial', 'steady', ?, 'success', ?, ?)",
            (
                ("session-full", "source-full", 0, 100_000_000_000),
                ("session-crossing", "source-crossing", 60_000_000_000, 90_000_000_000),
            ),
        )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    expected = {
        "overall": (1 / 4, 1 / 2, 13 / 10),
        "last30s": (1 / 6, 11 / 10, 5 / 3),
        "drop_first_20pct": (5 / 16, 5 / 8, 11 / 8),
        "steady_occupancy": (1 / 2, 37 / 30, 2),
        "steady_strip_10pct": (1 / 2, 31 / 24, 2),
    }
    assert summary.target_active_sessions == 2
    assert summary.target_concurrency is None
    assert summary.window_metadata["steady_occupancy"]["start_ns"] == 60_000_000_000
    assert summary.window_metadata["steady_occupancy"]["end_ns"] == 90_000_000_000
    for window, values in expected.items():
        metrics = summary.window_metrics[window]
        assert metrics["successful_concurrency"]["value"] == pytest.approx(values[0])
        assert metrics["actual_in_flight_concurrency"]["value"] == pytest.approx(values[1])
        assert metrics["actual_active_sessions"]["value"] == pytest.approx(values[2])

    with facts.database.connect() as connection:
        rows = connection.execute(
            "SELECT window,metric,value,unit FROM metric_points WHERE trial_id='trial' "
            "AND metric IN ('target_concurrency','target_active_sessions',"
            "'successful_concurrency','actual_in_flight_concurrency',"
            "'actual_active_sessions') ORDER BY window,metric"
        ).fetchall()

    targets = [row for row in rows if row[1].startswith("target_")]
    assert targets == [("overall", "target_active_sessions", 2.0, "sessions")]
    assert len(rows) == 16
    assert {row[3] for row in rows if row[1] != "target_active_sessions"} == {
        "requests",
        "sessions",
    }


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
async def test_overall_ttft_statistics_flow_from_persisted_facts_to_report(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(tmp_path / "overall-ttft.db")
    await facts.start()
    publisher = EventPublisher(facts.ingest)
    for index in range(10):
        result = _success_result(index, (index + 11) * 1_000_000_000)
        result = replace(
            result,
            first_output_offset_ns=result.started_offset_ns + (index + 1) * 1_000_000,
        )
        await publisher.publish(
            "run", "trial", RequestCompleted(result.spec.request_id, result)
        )
    missing_ttft = replace(
        _success_result(10, 21_000_000_000), first_output_offset_ns=None
    )
    await publisher.publish(
        "run",
        "trial",
        RequestCompleted(missing_ttft.spec.request_id, missing_ttft),
    )
    await facts.close()

    projection.project(TrialProjectionRequest("trial", 21_000_000_000))

    with facts.database.connect() as connection:
        rows = connection.execute(
            "SELECT statistic,value,unit,availability FROM metric_points "
            "WHERE trial_id='trial' AND scope='trial' AND window='overall' "
            "AND metric='ttft' AND formula_version=? ORDER BY statistic",
            (FORMULA_VERSION,),
        ).fetchall()
        connection.execute(
            "UPDATE request_results SET first_output_ns=started_ns+999000000 "
            "WHERE trial_id='trial'"
        )
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version"
            ") VALUES ('trial','trial','','overall','ttft','am',999,'ms','5')"
        )

    points = {statistic: value for statistic, value, _unit, _availability in rows}
    assert set(points) == {
        "n", "eligible_n", "am", "std", "tm", "p1", "p5", "p10",
        "p50", "p90", "p95", "p99", "min", "max",
    }
    assert points == pytest.approx(
        {
            "n": 10,
            "eligible_n": 11,
            "am": 5.5,
            "std": 3.0276503540974917,
            "tm": 5.5,
            "p1": 1,
            "p5": 1,
            "p10": 1,
            "p50": 5,
            "p90": 9,
            "p95": 10,
            "p99": 10,
            "min": 1,
            "max": 10,
        }
    )
    assert {unit for _statistic, _value, unit, _availability in rows} == {
        "ms", "samples"
    }
    assert {availability for _statistic, _value, _unit, availability in rows} == {
        "available"
    }

    report = ReportQueryService(facts.database.path).load_trial("trial")
    assert report.summary["window_metrics"]["overall"]["ttft"]["am"] == 5.5
    html = render_trial_html(report)
    search_windows = "overall last 30s drop first 20% steady occupancy steady strip 10%"
    assert (
        f'<tr data-search="ttft n / eligible {search_windows}"><td>TTFT</td>'
        "<td>N / eligible</td>"
        "<td>samples</td><td>10/11</td>"
    ) in html
    assert (
        f'<tr data-search="ttft am {search_windows}"><td>TTFT</td><td>AM</td><td>ms</td>'
        "<td>5.500</td>"
    ) in html
    assert "signal_not_applicable" in html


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

    assert _workload_values(summary) == {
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


def test_workload_throughput_uses_terminal_logical_requests_in_all_five_windows(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(
        tmp_path / "five-window-throughput.db", config={"concurrency": 1}
    )
    facts.record_measured_bounds("trial", 5_000_000_000, 105_000_000_000)
    with facts.database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="occupancy-only",
            started_ns=5_000_000_000,
            completed_ns=105_000_000_000,
            outcome="failed",
        )
        for attempt_id, started_ns, completed_ns, prompt, completion, cached in (
            ("before-measured", 4_000_000_000, 6_000_000_000, 100, 20, 10),
            ("core-boundary", 15_000_000_000, 20_000_000_000, 10, 2, 0),
            ("middle", 30_000_000_000, 40_000_000_000, 20, 4, 5),
            ("tail-boundary", 75_000_000_000, 80_000_000_000, 30, 6, 10),
            ("after-measured", 100_000_000_000, 106_000_000_000, 100, 20, 10),
        ):
            _insert_attempt(
                connection,
                attempt_id=attempt_id,
                started_ns=started_ns,
                completed_ns=completed_ns,
            )
            connection.execute(
                "UPDATE request_results SET prompt_tokens=?,completion_tokens=?,cached_tokens=? "
                "WHERE attempt_id=?",
                (prompt, completion, cached, attempt_id),
            )
        connection.execute(
            "INSERT INTO request_results("
            "attempt_id,request_id,trial_id,phase,source_request_id,outcome,scheduled_ns,"
            "started_ns,first_output_ns,completed_ns,token_offsets_json,itl_ns_json,"
            "prompt_tokens,completion_tokens,cached_tokens) VALUES ("
            "'orphan-attempt','orphan','trial','steady','orphan','success',50000000000,"
            "50000000000,51000000000,60000000000,'[]','[]',100,20,10)"
        )

    summary = projection.project(TrialProjectionRequest("trial", 1))

    assert _workload_values(summary) == {
        "overall": {
            "rps": 3 / 100,
            "prompt": 60 / 100,
            "new_prompt": 45 / 100,
            "cached_prompt": 15 / 100,
            "completion": 12 / 100,
            "total": 72 / 100,
        },
        "last30s": {
            "rps": 1 / 30,
            "prompt": 30 / 30,
            "new_prompt": 20 / 30,
            "cached_prompt": 10 / 30,
            "completion": 6 / 30,
            "total": 36 / 30,
        },
        "drop_first_20pct": {
            "rps": 2 / 80,
            "prompt": 50 / 80,
            "new_prompt": 35 / 80,
            "cached_prompt": 15 / 80,
            "completion": 10 / 80,
            "total": 60 / 80,
        },
        "steady_occupancy": {
            "rps": 3 / 100,
            "prompt": 60 / 100,
            "new_prompt": 45 / 100,
            "cached_prompt": 15 / 100,
            "completion": 12 / 100,
            "total": 72 / 100,
        },
        "steady_strip_10pct": {
            "rps": 3 / 80,
            "prompt": 60 / 80,
            "new_prompt": 45 / 80,
            "cached_prompt": 15 / 80,
            "completion": 12 / 80,
            "total": 72 / 80,
        },
    }
    with facts.database.connect() as connection:
        points = connection.execute(
            "SELECT window,metric,value,unit,availability FROM metric_points "
            "WHERE trial_id='trial' AND statistic='value' AND metric LIKE 'workload_%' "
            "ORDER BY window,metric"
        ).fetchall()
        connection.execute(
            "UPDATE runs SET status='completed',completed_at=CURRENT_TIMESTAMP WHERE run_id='run'"
        )
    assert len(points) == 5 * 6
    assert {unit for _window, metric, _value, unit, _availability in points if metric == "workload_rps"} == {"req/s"}
    assert {
        unit for _window, metric, _value, unit, _availability in points
        if metric != "workload_rps"
    } == {"tokens/s"}
    assert {availability for *_rest, availability in points} == {"available"}
    statistics = list(ReportQueryService(facts.database.path).statistics_rows("trial"))
    workload_rows = [row for row in statistics if row[5].startswith("workload_")]
    assert len(workload_rows) == 5 * 6
    assert {row[5] for row in workload_rows} == {
        "workload_rps",
        "workload_prompt",
        "workload_new_prompt",
        "workload_cached_prompt",
        "workload_completion",
        "workload_total",
    }
    assert any(row[5] == "decode_throughput" for row in statistics)
    csv_output = ReportQueryService(facts.database.path).export(
        "trial", "csv", tmp_path / "five-window-throughput.csv"
    )
    with csv_output.open(encoding="utf-8", newline="") as stream:
        exported = list(csv.reader(stream))
    assert sum(row[5].startswith("workload_") for row in exported[1:]) == 5 * 6


def test_tail_windows_include_only_requests_fully_inside_their_wall_clock_bounds(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(tmp_path / "tail-boundaries.db")
    facts.record_measured_bounds("trial", 0, 100_000_000_000)
    with facts.database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="tail-crossing",
            started_ns=69_000_000_000,
            completed_ns=75_000_000_000,
        )
        _insert_attempt(
            connection,
            attempt_id="tail-boundary",
            started_ns=70_000_000_000,
            completed_ns=75_000_000_000,
        )
        _insert_attempt(
            connection,
            attempt_id="drop-boundary",
            started_ns=20_000_000_000,
            completed_ns=25_000_000_000,
        )
        _insert_attempt(
            connection,
            attempt_id="drop-crossing",
            started_ns=19_000_000_000,
            completed_ns=25_000_000_000,
        )
        _insert_attempt(
            connection,
            attempt_id="tail-after-end",
            started_ns=95_000_000_000,
            completed_ns=105_000_000_000,
        )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    assert summary.window_metadata == {
        "overall": {
            "start_ns": 0,
            "end_ns": 100_000_000_000,
            "duration_ns": 100_000_000_000,
            "available": True,
            "unavailable_reason": None,
        },
        "last30s": {
            "start_ns": 70_000_000_000,
            "end_ns": 100_000_000_000,
            "duration_ns": 30_000_000_000,
            "available": True,
            "unavailable_reason": None,
        },
        "drop_first_20pct": {
            "start_ns": 20_000_000_000,
            "end_ns": 100_000_000_000,
            "duration_ns": 80_000_000_000,
            "available": True,
            "unavailable_reason": None,
        },
        "steady_occupancy": {
            "start_ns": None,
            "end_ns": None,
            "duration_ns": None,
            "available": False,
            "unavailable_reason": "signal_not_applicable",
        },
        "steady_strip_10pct": {
            "start_ns": None,
            "end_ns": None,
            "duration_ns": None,
            "available": False,
            "unavailable_reason": "signal_not_applicable",
        },
    }
    assert summary.window_metrics["overall"]["ttft"]["n"] == 4
    assert summary.window_metrics["last30s"]["ttft"]["n"] == 1
    assert summary.window_metrics["drop_first_20pct"]["ttft"]["n"] == 3

    with facts.database.connect() as connection:
        persisted_windows = connection.execute(
            "SELECT window,start_ns,end_ns,duration_ns,available,unavailable_reason,"
            "formula_version FROM trial_windows WHERE trial_id='trial' ORDER BY rowid"
        ).fetchall()
        unavailable_tail = connection.execute(
            "SELECT value,availability,unavailable_reason,valid_sample_count,"
            "expected_sample_count,missing_sample_count FROM metric_points "
            "WHERE trial_id='trial' AND window='last30s' AND metric='session_duration' "
            "AND statistic='am'"
        ).fetchone()
        last30_contract = {
            (metric, statistic)
            for metric, statistic in connection.execute(
                "SELECT metric,statistic FROM metric_points "
                "WHERE trial_id='trial' AND window='last30s' AND scope='trial'"
            )
        }
        unavailable_steady = connection.execute(
            "SELECT metric,statistic,value,availability,unavailable_reason,"
            "valid_sample_count,expected_sample_count,missing_sample_count "
            "FROM metric_points WHERE trial_id='trial' AND window='steady_occupancy' "
            "AND scope='trial' ORDER BY metric,statistic"
        ).fetchall()
        connection.execute(
            "UPDATE runs SET status='completed',completed_at=CURRENT_TIMESTAMP "
            "WHERE run_id='run'"
        )

    assert all(row[-1] == FORMULA_VERSION for row in persisted_windows)
    assert persisted_windows[1] == (
        "last30s", 70_000_000_000, 100_000_000_000, 30_000_000_000, 1, None,
        FORMULA_VERSION,
    )
    assert unavailable_tail == (None, "unavailable", "no_valid_samples", 0, 0, 0)
    assert {(row[0], row[1]) for row in unavailable_steady} == last30_contract
    assert all(
        row[2:] == (None, "unavailable", "signal_not_applicable", 0, 0, 0)
        for row in unavailable_steady
    )

    service = ReportQueryService(facts.database.path)
    csv_output = service.export("trial", "csv", tmp_path / "unavailable-windows.csv")
    with csv_output.open(encoding="utf-8", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    steady_csv = [row for row in csv_rows if row["window"] == "steady_occupancy"]
    assert {(row["metric"], row["statistic"]) for row in steady_csv} == last30_contract
    assert all(
        row["value"] == ""
        and row["availability"] == "unavailable"
        and row["unavailable_reason"] == "signal_not_applicable"
        for row in steady_csv
    )

    from openpyxl import load_workbook

    xlsx_output = service.export("trial", "xlsx", tmp_path / "unavailable-windows.xlsx")
    workbook = load_workbook(xlsx_output, read_only=True, data_only=True)
    rows = list(workbook["metric_statistics"].iter_rows(values_only=True))
    header = {name: index for index, name in enumerate(rows[0])}
    steady_xlsx = [row for row in rows[1:] if row[header["window"]] == "steady_occupancy"]
    assert {
        (row[header["metric"]], row[header["statistic"]]) for row in steady_xlsx
    } == last30_contract
    assert all(
        row[header["value"]] is None
        and row[header["availability"]] == "unavailable"
        and row[header["unavailable_reason"]] == "signal_not_applicable"
        for row in steady_xlsx
    )

    html = render_trial_html(ReportQueryService(facts.database.path).load_trial("trial"))
    assert all(label in html for label in ("Overall", "Last 30s", "Drop first 20%"))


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
    decode = summary.window_metrics["overall"]["decode_throughput"]
    assert decode["hm"] == pytest.approx(1000 / ((4000 + 800 + 2000) / 3))
    assert decode["twm"] == pytest.approx(15 / 16)
    assert summary.token_cache_observable_requests == 2
    assert summary.token_cache_hit_requests == 1
    assert summary.token_cache_observation_rate == pytest.approx(2 / 3)
    assert summary.token_cache_request_hit_rate == pytest.approx(1 / 2)
    assert summary.token_cache_token_hit_rate == pytest.approx(5 / 30)
    overall = _workload_values(summary)["overall"]
    assert overall is not None
    assert overall["prompt"] == pytest.approx(6.0)
    assert overall["completion"] == pytest.approx(1.9)
    assert overall["total"] == pytest.approx(7.9)
    assert overall["cached_prompt"] is None
    assert overall["new_prompt"] is None
    with facts.database.connect() as connection:
        cache_points = connection.execute(
            "SELECT metric,value,unit,availability FROM metric_points "
            "WHERE trial_id='trial' AND window='overall' "
            "AND metric IN ('workload_cached_prompt','workload_new_prompt') "
            "AND statistic='value' ORDER BY metric"
        ).fetchall()
    assert cache_points == [
        ("workload_cached_prompt", None, "tokens/s", "unavailable"),
        ("workload_new_prompt", None, "tokens/s", "unavailable"),
    ]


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
async def test_projection_sparse_windows_do_not_fall_back_to_overall(tmp_path: Path) -> None:
    facts, projection = _started_trial(tmp_path / "sparse.db")
    await _persist_successes(facts, ((20_000_000_000, 10, 5, 2),))

    windows = _workload_values(
        projection.project(TrialProjectionRequest("trial", 100_000_000_000))
    )

    assert windows == {
        "overall": {
            "rps": 0.01,
            "prompt": 0.1,
            "new_prompt": 0.08,
            "cached_prompt": 0.02,
            "completion": 0.05,
            "total": 0.15,
        },
        "last30s": None,
        "drop_first_20pct": None,
    }
    with facts.database.connect() as connection:
        unavailable = connection.execute(
            "SELECT window,metric,value,unit,availability FROM metric_points "
            "WHERE trial_id='trial' AND window IN ('last30s','drop_first_20pct') "
            "AND metric LIKE 'workload_%' AND statistic='value' "
            "ORDER BY window,metric"
        ).fetchall()
    assert len(unavailable) == 12
    assert all(value is None for _window, _metric, value, _unit, _availability in unavailable)
    assert {unit for _window, metric, _value, unit, _availability in unavailable if metric == "workload_rps"} == {"req/s"}
    assert {
        unit for _window, metric, _value, unit, _availability in unavailable
        if metric != "workload_rps"
    } == {"tokens/s"}
    assert {availability for *_rest, availability in unavailable} == {"unavailable"}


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
@pytest.mark.qualification
async def test_projection_python_memory_is_bounded_by_successful_fact_count(
    tmp_path: Path,
) -> None:
    await _projection_peak_bytes(tmp_path / "small.db", 500)
    large_peak = await _projection_peak_bytes(tmp_path / "large.db", 12_000)

    # Projection statistics use SQLite-owned aggregation and a fixed reader
    # batch; the high-water must stay bounded as fact count grows.
    assert large_peak < 4_000_000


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


def test_projection_keeps_raw_request_and_session_facts_immutable(tmp_path: Path) -> None:
    facts, projection = _started_trial(tmp_path / "raw-facts.db")
    with facts.database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="attempt-1",
            started_ns=1_000_000_000,
            completed_ns=1_100_000_000,
        )
        before = {
            table: connection.execute(
                f"SELECT * FROM {table} WHERE trial_id='trial' ORDER BY rowid"
            ).fetchall()
            for table in (
                "logical_requests",
                "request_results",
                "arrival_facts",
                "session_results",
                "session_lifecycle_facts",
                "session_runtime_facts",
            )
        }

    summary = projection.project(TrialProjectionRequest("trial", 2_000_000_000))

    with sqlite3.connect(facts.database.path) as connection:
        after = {
            table: connection.execute(
                f"SELECT * FROM {table} WHERE trial_id='trial' ORDER BY rowid"
            ).fetchall()
            for table in before
        }

    assert summary.succeeded == 1
    assert after == before
