from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from perf_benchmark.results.formulas import FORMULA_VERSION, WINDOW_ORDER
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.reports import ReportQueryService
from perf_benchmark.results.schema import ResultDatabase
from result_facts_support import STEADY_POLICY, run_facts, trial_facts


def _started_trial(path: Path, *, concurrency: int | None = None) -> tuple[ResultDatabase, TrialProjection]:
    database = ResultDatabase(path)
    facts = PersistedFactIngestion(database)
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind="fixed-concurrency",
        config={} if concurrency is None else {"concurrency": concurrency},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(),
    )
    facts.record_measured_bounds("trial", 0, 100_000_000_000)
    return database, TrialProjection(database)


def _insert_attempt(
    connection: sqlite3.Connection,
    *,
    attempt_id: str,
    started_ns: int,
    first_output_ns: int,
    completed_ns: int,
    prompt_tokens: int,
    completion_tokens: int,
    outcome: str = "success",
) -> None:
    connection.execute(
        "INSERT INTO request_results("
        "attempt_id,request_id,trial_id,phase,source_request_id,outcome,scheduled_ns,"
        "started_ns,first_output_ns,completed_ns,token_offsets_json,itl_ns_json,"
        "prompt_tokens,completion_tokens,cached_tokens) "
        "VALUES (?,?,'trial','steady',?,?,?, ?,?,?,'[]','[]',?,?,0)",
        (
            attempt_id,
            attempt_id,
            attempt_id,
            outcome,
            started_ns,
            started_ns,
            first_output_ns,
            completed_ns,
            prompt_tokens,
            completion_tokens,
        ),
    )
    connection.execute(
        "INSERT INTO logical_requests("
        "request_id,trial_id,phase,source_request_id,outcome,terminal_attempt_id,"
        "offered_ns,completed_ns,attempt_count) "
        "VALUES (?,'trial','steady',?,?,?,?,?,1)",
        (
            attempt_id,
            attempt_id,
            outcome,
            attempt_id,
            started_ns,
            completed_ns,
        ),
    )


def test_prefill_and_decode_weighted_means_use_each_window_request_set(
    tmp_path: Path,
) -> None:
    database, projection = _started_trial(tmp_path / "weighted-means.db", concurrency=1)
    with database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="occupancy-anchor",
            started_ns=0,
            first_output_ns=1,
            completed_ns=100_000_000_000,
            prompt_tokens=1,
            completion_tokens=1,
            outcome="failed",
        )
        _insert_attempt(
            connection,
            attempt_id="overall-steady",
            started_ns=5_000_000_000,
            first_output_ns=9_000_000_000,
            completed_ns=15_000_000_000,
            prompt_tokens=120,
            completion_tokens=13,
        )
        _insert_attempt(
            connection,
            attempt_id="drop-first",
            started_ns=20_000_000_000,
            first_output_ns=22_000_000_000,
            completed_ns=95_000_000_000,
            prompt_tokens=40,
            completion_tokens=74,
        )
        _insert_attempt(
            connection,
            attempt_id="all-windows",
            started_ns=75_000_000_000,
            first_output_ns=76_000_000_000,
            completed_ns=85_000_000_000,
            prompt_tokens=10,
            completion_tokens=10,
        )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    assert all(summary.window_metadata[window]["available"] for window in WINDOW_ORDER)
    expected = {
        "overall": {
            "prefill": (3, 20.0, 180 / 11, 450 / 17, 20.0),
            "decode": (3, 4 / 3, 6 / 5, 53 / 47, 4 / 3),
        },
        "last30s": {
            "prefill": (1, 10.0, 10.0, 10.0, 10.0),
            "decode": (1, 1.0, 1.0, 1.0, 1.0),
        },
        "drop_first_20pct": {
            "prefill": (2, 15.0, 40 / 3, 18.0, 15.0),
            "decode": (2, 1.0, 1.0, 1.0, 1.0),
        },
        "steady_occupancy": {
            "prefill": (3, 20.0, 180 / 11, 450 / 17, 20.0),
            "decode": (3, 4 / 3, 6 / 5, 53 / 47, 4 / 3),
        },
        "steady_strip_10pct": {
            "prefill": (1, 10.0, 10.0, 10.0, 10.0),
            "decode": (1, 1.0, 1.0, 1.0, 1.0),
        },
    }
    for window, window_expected in expected.items():
        for short_name, metric in (
            ("prefill", "prefill_throughput"),
            ("decode", "decode_throughput"),
        ):
            n, am, hm, twm, tm = window_expected[short_name]
            values = summary.window_metrics[window][metric]
            assert values["n"] == n
            assert values["am"] == pytest.approx(am)
            assert values["hm"] == pytest.approx(hm)
            assert values["twm"] == pytest.approx(twm)
            assert values["tm"] == pytest.approx(tm)

    overall = summary.window_metrics["overall"]
    assert overall["decode_throughput"]["twm"] == pytest.approx(53 / 47)
    assert overall["decode_throughput"]["hm"] == pytest.approx(6 / 5)
    assert overall["workload_completion"]["value"] == pytest.approx(0.97)
    assert len(
        {
            overall["decode_throughput"]["twm"],
            overall["decode_throughput"]["hm"],
            overall["workload_completion"]["value"],
        }
    ) == 3

    with database.connect() as connection:
        persisted = connection.execute(
            "SELECT window,metric,statistic,value,availability FROM metric_points "
            "WHERE trial_id='trial' AND metric IN ('prefill_throughput','decode_throughput') "
            "AND statistic IN ('hm','twm') ORDER BY window,metric,statistic"
        ).fetchall()
    assert len(persisted) == len(WINDOW_ORDER) * 2 * 2
    assert {availability for *_prefix, availability in persisted} == {"available"}
    assert all(value is not None for _window, _metric, _statistic, value, _status in persisted)

    html = render_trial_html(ReportQueryService(database.path).load_trial("trial"))
    assert "Decode throughput</td><td>HM</td>" in html
    assert "Decode throughput</td><td>Token-WM</td>" in html
    assert "Output throughput</td><td>Value</td>" in html


def test_unlocated_metric_samples_do_not_supply_window_throughput_statistics(
    tmp_path: Path,
) -> None:
    database, projection = _started_trial(tmp_path / "unavailable-weighted-means.db")
    with database.connect() as connection:
        connection.executemany(
            "INSERT INTO metric_samples(trial_id,request_id,metric,value,formula_version) "
            "VALUES ('trial',?,?,?,?)",
            (
                ("prefill-zero", "prefill_throughput", 0.0, FORMULA_VERSION),
                ("prefill-negative", "prefill_throughput", -2.0, FORMULA_VERSION),
                ("decode-zero", "decode_throughput", 0.0, FORMULA_VERSION),
                ("decode-negative", "decode_throughput", -4.0, FORMULA_VERSION),
            ),
        )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    assert summary.window_metrics["overall"]["prefill_throughput"]["hm"] is None
    assert summary.window_metrics["overall"]["prefill_throughput"]["twm"] is None
    assert summary.window_metrics["overall"]["decode_throughput"]["hm"] is None
    assert summary.window_metrics["overall"]["decode_throughput"]["twm"] is None
    with database.connect() as connection:
        unavailable = connection.execute(
            "SELECT metric,statistic,availability,unavailable_reason,valid_sample_count "
            "FROM metric_points WHERE trial_id='trial' AND window='overall' "
            "AND metric IN ('prefill_throughput','decode_throughput') "
            "AND statistic IN ('hm','twm') ORDER BY metric,statistic"
        ).fetchall()
    assert unavailable == [
        ("decode_throughput", "hm", "unavailable", "no_valid_samples", 0),
        ("decode_throughput", "twm", "unavailable", "no_valid_samples", 0),
        ("prefill_throughput", "hm", "unavailable", "no_valid_samples", 0),
        ("prefill_throughput", "twm", "unavailable", "no_valid_samples", 0),
    ]


def test_unlocated_positive_metric_samples_do_not_bypass_window_membership(
    tmp_path: Path,
) -> None:
    database, projection = _started_trial(tmp_path / "missing-token-weights.db")
    with database.connect() as connection:
        connection.executemany(
            "INSERT INTO metric_samples(trial_id,request_id,metric,value,formula_version) "
            "VALUES ('trial',?,?,?,?)",
            (
                ("prefill", "prefill_throughput", 10.0, FORMULA_VERSION),
                ("decode", "decode_throughput", 4.0, FORMULA_VERSION),
            ),
        )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    assert summary.window_metrics["overall"]["prefill_throughput"]["hm"] is None
    assert summary.window_metrics["overall"]["decode_throughput"]["hm"] is None
    assert summary.window_metrics["overall"]["prefill_throughput"]["twm"] is None
    assert summary.window_metrics["overall"]["decode_throughput"]["twm"] is None
    with database.connect() as connection:
        points = connection.execute(
            "SELECT metric,statistic,value,availability,unavailable_reason "
            "FROM metric_points WHERE trial_id='trial' AND window='overall' "
            "AND metric IN ('prefill_throughput','decode_throughput') "
            "AND statistic IN ('hm','twm') ORDER BY metric,statistic"
        ).fetchall()
    assert points == [
        ("decode_throughput", "hm", None, "unavailable", "no_valid_samples"),
        ("decode_throughput", "twm", None, "unavailable", "no_valid_samples"),
        ("prefill_throughput", "hm", None, "unavailable", "no_valid_samples"),
        ("prefill_throughput", "twm", None, "unavailable", "no_valid_samples"),
    ]
