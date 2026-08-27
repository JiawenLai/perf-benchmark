from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from result_facts_support import STEADY_POLICY, run_facts, trial_facts

from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.reports import ReportQueryService
from perf_benchmark.results.schema import ResultDatabase


def _started_trial(
    path: Path, *, concurrency: int | None = None
) -> tuple[PersistedFactIngestion, TrialProjection]:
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
    return facts, TrialProjection(database)


def _insert_attempt(
    connection: sqlite3.Connection,
    *,
    attempt_id: str,
    started_ns: int,
    first_output_ns: int | None,
    completed_ns: int,
    completion_tokens: int,
    outcome: str = "success",
) -> None:
    connection.execute(
        "INSERT INTO request_results("
        "attempt_id,request_id,trial_id,phase,source_request_id,outcome,scheduled_ns,"
        "started_ns,first_output_ns,completed_ns,token_offsets_json,itl_ns_json,"
        "prompt_tokens,completion_tokens,cached_tokens"
        ") VALUES (?,?,'trial','steady',?,?,?,?,?,?,'[]','[]',10,?,0)",
        (
            attempt_id,
            attempt_id,
            attempt_id,
            outcome,
            started_ns,
            started_ns,
            first_output_ns,
            completed_ns,
            completion_tokens,
        ),
    )
    connection.execute(
        "INSERT INTO logical_requests("
        "request_id,trial_id,phase,source_request_id,outcome,terminal_attempt_id,"
        "offered_ns,completed_ns,attempt_count"
        ") VALUES (?,'trial','steady',?,?,?,?,?,1)",
        (
            attempt_id,
            attempt_id,
            outcome,
            attempt_id,
            started_ns,
            completed_ns,
        ),
    )


def test_tpot_token_weighted_mean_uses_decode_tokens_inside_each_window(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(
        tmp_path / "tpot-token-weighted.db", concurrency=1
    )
    facts.record_measured_bounds("trial", 0, 100_000_000_000)
    attempts = (
        # Keeps occupancy steady for the measured interval but has zero decode weight.
        ("occupancy", 0, 1_000_000_000, 100_000_000_000, 1, "success"),
        # TPOT 2,000 ms/token with decode-token weight 2.
        ("core-slow", 10_000_000_000, 16_000_000_000, 20_000_000_000, 3, "success"),
        # TPOT 1,000 ms/token with decode-token weight 8.
        ("tail-fast", 80_000_000_000, 82_000_000_000, 90_000_000_000, 9, "success"),
        # Crosses the last-30s start, so it is excluded only from that tail window.
        ("tail-crossing", 69_000_000_000, 72_000_000_000, 80_000_000_000, 3, "success"),
        # Zero TPOT remains valid when its decode-token weight is positive.
        ("zero-tpot", 75_000_000_000, 85_000_000_000, 85_000_000_000, 5, "success"),
        ("zero-weight", 75_000_000_000, 80_000_000_000, 85_000_000_000, 1, "success"),
        ("missing-tpot", 75_000_000_000, None, 85_000_000_000, 5, "success"),
        ("failed", 75_000_000_000, 77_000_000_000, 85_000_000_000, 9, "failed"),
        # A measured-phase fact outside measured bounds must not affect overall Token-WM.
        ("after-measured", 95_000_000_000, 97_000_000_000, 105_000_000_000, 101, "success"),
    )
    with facts.database.connect() as connection:
        for attempt_id, started_ns, first_ns, completed_ns, tokens, outcome in attempts:
            _insert_attempt(
                connection,
                attempt_id=attempt_id,
                started_ns=started_ns,
                first_output_ns=first_ns,
                completed_ns=completed_ns,
                completion_tokens=tokens,
                outcome=outcome,
            )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    token_weighted_means = {
        window: metrics["tpot"]["twm"]
        for window, metrics in summary.window_metrics.items()
    }
    assert token_weighted_means == pytest.approx(
        {
            "overall": 1_250,
            "last30s": 2_000 / 3,
            "drop_first_20pct": 8_000 / 7,
            "steady_occupancy": 1_250,
            "steady_strip_10pct": 1_250,
        }
    )
    assert summary.output_token_throughput == pytest.approx(27 / 100)

    with facts.database.connect() as connection:
        persisted = connection.execute(
            "SELECT window,value,unit,availability FROM metric_points "
            "WHERE trial_id='trial' AND metric='tpot' AND statistic='twm' ORDER BY rowid"
        ).fetchall()
        output_throughput = connection.execute(
            "SELECT value,unit FROM metric_points WHERE trial_id='trial' "
            "AND window='overall' AND metric='workload_completion' AND statistic='value'"
        ).fetchone()
    assert [row[0] for row in persisted] == list(summary.window_metrics)
    assert [row[1] for row in persisted] == pytest.approx(list(token_weighted_means.values()))
    assert {(unit, availability) for _window, _value, unit, availability in persisted} == {
        ("ms/token", "available")
    }
    assert output_throughput == (pytest.approx(27 / 100), "tokens/s")

    html = render_trial_html(ReportQueryService(facts.database.path).load_trial("trial"))
    assert '<tr data-search="tpot token-wm overall last 30s' in html
    assert '<td>TPOT</td><td>Token-WM</td>' in html


def test_tpot_token_weighted_mean_is_unavailable_without_positive_valid_weight(
    tmp_path: Path,
) -> None:
    facts, projection = _started_trial(tmp_path / "tpot-token-weighted-unavailable.db")
    facts.record_measured_bounds("trial", 0, 10_000_000_000)
    with facts.database.connect() as connection:
        _insert_attempt(
            connection,
            attempt_id="zero-decode-tokens",
            started_ns=1_000_000_000,
            first_output_ns=1_500_000_000,
            completed_ns=2_000_000_000,
            completion_tokens=1,
        )
        _insert_attempt(
            connection,
            attempt_id="missing-tpot",
            started_ns=3_000_000_000,
            first_output_ns=None,
            completed_ns=4_000_000_000,
            completion_tokens=9,
        )

    summary = projection.project(TrialProjectionRequest("trial", 10_000_000_000))

    assert {
        window: metrics["tpot"]["twm"]
        for window, metrics in summary.window_metrics.items()
        if summary.window_metadata[window]["available"]
    } == {
        "overall": None,
        "last30s": None,
        "drop_first_20pct": None,
    }
    with facts.database.connect() as connection:
        persisted = connection.execute(
            "SELECT window,value,availability,unavailable_reason FROM metric_points "
            "WHERE trial_id='trial' AND metric='tpot' AND statistic='twm' ORDER BY rowid"
        ).fetchall()
    assert persisted == [
        ("overall", None, "unavailable", "no_valid_samples"),
        ("last30s", None, "unavailable", "no_valid_samples"),
        ("drop_first_20pct", None, "unavailable", "no_valid_samples"),
        ("steady_occupancy", None, "unavailable", "signal_not_applicable"),
        ("steady_strip_10pct", None, "unavailable", "signal_not_applicable"),
    ]
