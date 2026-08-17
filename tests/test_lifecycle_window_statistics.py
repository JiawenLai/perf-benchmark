from __future__ import annotations

from pathlib import Path

import pytest

from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.projection import TrialProjection, TrialProjectionRequest
from perf_benchmark.results.reporting.html import render_trial_html
from perf_benchmark.results.reports import ReportQueryService
from perf_benchmark.results.schema import ResultDatabase
from result_facts_support import STEADY_POLICY, run_facts, trial_facts


def _started_projection(
    path: Path,
    *,
    workload_kind: str = "fixed-concurrency",
    projection_policy: dict[str, object] | None = None,
) -> tuple[PersistedFactIngestion, TrialProjection]:
    facts = PersistedFactIngestion(ResultDatabase(path))
    facts.begin_run("run", effective_config={}, run_facts=run_facts())
    facts.begin_trial(
        "trial",
        "run",
        workload_kind=workload_kind,
        config={},
        projection_policy={"steady": STEADY_POLICY, **(projection_policy or {})},
        trial_facts=trial_facts(),
    )
    facts.record_measured_bounds("trial", 0, 100_000_000_000)
    return facts, TrialProjection(facts.database)


def _logical(
    connection,
    request_id: str,
    outcome: str,
    offered_s: int,
    completed_s: int,
    *,
    attempts: int,
    retries: int = 0,
    terminal_attempt_id: str | None = None,
) -> None:
    connection.execute(
        "INSERT INTO logical_requests("
        "request_id,trial_id,phase,source_request_id,outcome,terminal_attempt_id,"
        "offered_ns,completed_ns,attempt_count,retry_count) "
        "VALUES (?,'trial','steady',?,?,?,?,?,?,?)",
        (
            request_id,
            request_id,
            outcome,
            terminal_attempt_id,
            offered_s * 1_000_000_000,
            completed_s * 1_000_000_000,
            attempts,
            retries,
        ),
    )


def _attempt(
    connection,
    attempt_id: str,
    request_id: str,
    outcome: str,
    started_s: int,
    completed_s: int,
    *,
    cached_tokens: int | None = 0,
    prompt_tokens: int = 10,
) -> None:
    started_ns = started_s * 1_000_000_000
    connection.execute(
        "INSERT INTO request_results("
        "attempt_id,request_id,trial_id,phase,source_request_id,outcome,scheduled_ns,"
        "started_ns,first_output_ns,completed_ns,token_offsets_json,itl_ns_json,"
        "prompt_tokens,completion_tokens,cached_tokens) "
        "VALUES (?,?,'trial','steady',?,?,?,?,?,?,'[]','[]',?,2,?)",
        (
            attempt_id,
            request_id,
            request_id,
            outcome,
            started_ns,
            started_ns,
            started_ns + 100_000_000,
            completed_s * 1_000_000_000,
            prompt_tokens,
            cached_tokens,
        ),
    )


def _goodput_sample(connection, attempt_id: str, ttft_ms: float = 100) -> None:
    connection.execute(
        "INSERT INTO metric_samples(trial_id,request_id,metric,value,formula_version) "
        "VALUES ('trial',?,'ttft_ms',?,?)",
        (attempt_id, ttft_ms, FORMULA_VERSION),
    )


def test_window_lifecycle_and_goodput_use_logical_terminal_requests(tmp_path: Path) -> None:
    facts, projection = _started_projection(
        tmp_path / "lifecycle.db",
        projection_policy={
            "goodput": [{"metric": "ttft_ms", "operator": "<=", "threshold": 200}]
        },
    )
    with facts.database.connect() as connection:
        _logical(
            connection,
            "retried-success",
            "success",
            10,
            20,
            attempts=2,
            retries=1,
            terminal_attempt_id="retried-success-2",
        )
        _attempt(connection, "retried-success-1", "retried-success", "timeout", 10, 11)
        _attempt(connection, "retried-success-2", "retried-success", "success", 12, 20)
        _goodput_sample(connection, "retried-success-2")

        _logical(
            connection,
            "failed",
            "timeout",
            30,
            40,
            attempts=1,
            terminal_attempt_id="failed-1",
        )
        _attempt(connection, "failed-1", "failed", "timeout", 30, 40)
        _logical(connection, "rejected", "rejected", 50, 50, attempts=0)
        _logical(connection, "expired", "expired", 60, 60, attempts=0)

        _logical(
            connection,
            "crossing-success",
            "success",
            65,
            75,
            attempts=1,
            terminal_attempt_id="crossing-success-1",
        )
        _attempt(connection, "crossing-success-1", "crossing-success", "success", 65, 75)
        _goodput_sample(connection, "crossing-success-1")
        _logical(
            connection,
            "tail-success",
            "success",
            75,
            80,
            attempts=1,
            terminal_attempt_id="tail-success-1",
        )
        _attempt(connection, "tail-success-1", "tail-success", "success", 75, 80)
        _goodput_sample(connection, "tail-success-1")

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    overall = summary.window_metrics["overall"]
    assert {
        metric: overall[metric]["value"]
        for metric in (
            "offered",
            "admitted",
            "succeeded",
            "failed",
            "rejected",
            "expired",
            "attempts",
            "retries",
            "success_rate",
        )
    } == {
        "offered": 6,
        "admitted": 4,
        "succeeded": 3,
        "failed": 1,
        "rejected": 1,
        "expired": 1,
        "attempts": 5,
        "retries": 1,
        "success_rate": 0.5,
    }
    assert overall["goodput_qualified"]["value"] == 3
    assert overall["goodput_rate"]["value"] == pytest.approx(0.03)
    assert overall["goodput_percentage"]["value"] == 1.0

    tail = summary.window_metrics["last30s"]
    assert tail["offered"]["value"] == 1
    assert tail["attempts"]["value"] == 1
    assert tail["goodput_qualified"]["value"] == 1
    assert tail["goodput_rate"]["value"] == pytest.approx(1 / 30)
    assert tail["goodput_percentage"]["value"] == 1.0

    with facts.database.connect() as connection:
        points = connection.execute(
            "SELECT window,metric,value,unit,availability FROM metric_points "
            "WHERE trial_id='trial' AND statistic='value' AND metric IN "
            "('offered','admitted','attempts','retries','goodput_qualified',"
            "'goodput_rate','goodput_percentage')"
        ).fetchall()
    assert ("overall", "admitted", 4.0, "requests", "available") in points
    assert ("overall", "attempts", 5.0, "attempts", "available") in points
    assert ("last30s", "goodput_rate", pytest.approx(1 / 30), "req/s", "available") in points

    rendered = render_trial_html(ReportQueryService(facts.database.path).load_trial("trial"))
    for label in ("Offered", "Admitted", "Qualified requests", "Attempts", "Retries"):
        assert rendered.count(f">{label}<") == 1


def test_window_session_and_cache_statistics_preserve_unknown_usage(tmp_path: Path) -> None:
    facts, projection = _started_projection(
        tmp_path / "session-cache.db", workload_kind="fixed-active-sessions"
    )
    with facts.database.connect() as connection:
        for request_id, started_s, cached_tokens, prompt_tokens in (
            ("cache-hit", 10, 5, 10),
            ("cache-miss", 20, 0, 20),
            ("cache-unknown", 30, None, 30),
        ):
            attempt_id = request_id + "-1"
            _logical(
                connection,
                request_id,
                "success",
                started_s,
                started_s + 1,
                attempts=1,
                terminal_attempt_id=attempt_id,
            )
            _attempt(
                connection,
                attempt_id,
                request_id,
                "success",
                started_s,
                started_s + 1,
                cached_tokens=cached_tokens,
                prompt_tokens=prompt_tokens,
            )

        sessions = (
            ("complete", 10, 20, "success", 2, 2, 2),
            ("failed", 30, 40, "failed", 1, 1, 2),
            ("unfinished", 50, None, None, 0, 0, 3),
            ("crossing", 65, 75, "success", 1, 1, 1),
            ("tail", 75, 90, "success", 1, 1, 1),
        )
        for session_id, started_s, completed_s, outcome, started, completed, expected in sessions:
            connection.execute(
                "INSERT INTO session_results("
                "session_id,trial_id,phase,source_unit_id,outcome,started_ns,completed_ns,"
                "turns_completed,turns_started) VALUES (?,'trial','steady',?,?,?,?,?,?)",
                (
                    session_id,
                    session_id,
                    outcome,
                    started_s * 1_000_000_000,
                    None if completed_s is None else completed_s * 1_000_000_000,
                    completed,
                    started,
                ),
            )
            connection.execute(
                "INSERT INTO metric_points("
                "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version) "
                "VALUES ('trial','session',?,'overall','session_expected_turns','value',"
                "?,'turns','event-v1')",
                (session_id, expected),
            )

    summary = projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    overall = summary.window_metrics["overall"]
    assert overall["sessions_started"]["value"] == 5
    assert overall["sessions_completed"]["value"] == 3
    assert overall["sessions_failed"]["value"] == 1
    assert overall["session_success_rate"]["value"] == pytest.approx(3 / 5)
    assert overall["session_completed_turns_total"]["value"] == 5
    assert overall["session_expected_turns_total"]["value"] == 9
    assert overall["session_incomplete_count"]["value"] == 2

    tail = summary.window_metrics["last30s"]
    assert tail["sessions_started"]["value"] == 1
    assert tail["sessions_completed"]["value"] == 1
    assert tail["session_completed_turns_total"]["value"] == 1
    assert tail["session_expected_turns_total"]["value"] == 1
    assert tail["session_incomplete_count"]["value"] == 0

    assert overall["token_cache_observable_requests"]["value"] == 2
    assert overall["token_cache_hit_requests"]["value"] == 1
    assert overall["token_cache_observation_rate"]["value"] == pytest.approx(2 / 3)
    assert overall["token_cache_request_hit_rate"]["value"] == pytest.approx(1 / 2)
    assert overall["token_cache_token_hit_rate"]["value"] == pytest.approx(1 / 6)
    assert overall["total_cached_tokens"]["value"] is None
    assert overall["total_new_prompt_tokens"]["value"] is None
    assert overall["workload_cached_prompt"]["value"] is None
    assert overall["workload_new_prompt"]["value"] is None

    with facts.database.connect() as connection:
        points = connection.execute(
            "SELECT metric,value,unit,availability,unavailable_reason FROM metric_points "
            "WHERE trial_id='trial' AND window='overall' AND statistic='value' AND metric IN "
            "('session_completed_turns_total','session_expected_turns_total',"
            "'session_incomplete_count','token_cache_observation_rate',"
            "'token_cache_request_hit_rate','token_cache_token_hit_rate',"
            "'total_cached_tokens','total_new_prompt_tokens',"
            "'workload_cached_prompt','workload_new_prompt')"
        ).fetchall()
    assert ("session_completed_turns_total", 5.0, "turns", "available", None) in points
    assert ("session_incomplete_count", 2.0, "sessions", "available", None) in points
    assert ("token_cache_token_hit_rate", pytest.approx(1 / 6), "ratio", "available", None) in points
    for metric in (
        "total_cached_tokens",
        "total_new_prompt_tokens",
        "workload_cached_prompt",
        "workload_new_prompt",
    ):
        assert (
            metric,
            None,
            "tokens" if metric.startswith("total_") else "tokens/s",
            "unavailable",
            "cache_usage_unobservable",
        ) in points

    rendered = render_trial_html(ReportQueryService(facts.database.path).load_trial("trial"))
    for label in (
        "Session completed turns total",
        "Session expected turns total",
        "Incomplete sessions",
        "Cache observation rate",
        "Cache request hit rate",
        "Cache token hit rate",
    ):
        assert rendered.count(f">{label}<") == 1

    reprojected = projection.project(TrialProjectionRequest("trial", 100_000_000_000))
    assert reprojected.window_metrics["overall"]["session_expected_turns_total"]["value"] == 9
    with facts.database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM metric_points WHERE trial_id='trial' AND scope='session' "
            "AND metric='session_expected_turns' AND formula_version='event-v1'"
        ).fetchone() == (5,)


def test_unobservable_cache_rates_are_persisted_as_unavailable(tmp_path: Path) -> None:
    facts, projection = _started_projection(tmp_path / "cache-unobservable.db")
    with facts.database.connect() as connection:
        _logical(
            connection,
            "unknown",
            "success",
            10,
            11,
            attempts=1,
            terminal_attempt_id="unknown-1",
        )
        _attempt(
            connection,
            "unknown-1",
            "unknown",
            "success",
            10,
            11,
            cached_tokens=None,
        )

    projection.project(TrialProjectionRequest("trial", 100_000_000_000))

    with facts.database.connect() as connection:
        points = connection.execute(
            "SELECT metric,value,unit,availability,unavailable_reason FROM metric_points "
            "WHERE trial_id='trial' AND window='overall' AND statistic='value' "
            "AND metric LIKE 'token_cache_%' ORDER BY metric"
        ).fetchall()
    assert points == [
        ("token_cache_hit_requests", 0.0, "requests", "available", None),
        ("token_cache_observable_requests", 0.0, "requests", "available", None),
        ("token_cache_observation_rate", 0.0, "ratio", "available", None),
        (
            "token_cache_request_hit_rate",
            None,
            "ratio",
            "unavailable",
            "cache_usage_unobservable",
        ),
        (
            "token_cache_token_hit_rate",
            None,
            "ratio",
            "unavailable",
            "cache_usage_unobservable",
        ),
    ]
