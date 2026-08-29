from __future__ import annotations

import sqlite3
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from perf_benchmark.cli.commands.run_console import (
    _CompletionColumn,
    _RateColumn,
    _progress_snapshot,
)
from perf_benchmark.plugins.delivery.console_reporter.render import (
    print_console_report,
)
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase
from result_facts_support import STEADY_POLICY, run_facts, trial_facts


def test_progress_snapshot_reads_current_trial_capacity_and_counts(tmp_path: Path) -> None:
    database = tmp_path / "progress.db"
    result_database = ResultDatabase(database)
    ingestion = PersistedFactIngestion(result_database)
    ingestion.begin_run("run-1", effective_config={}, run_facts=run_facts())
    ingestion.begin_trial(
        "run-1-trial-0001", "run-1", workload_kind="fixed-concurrency",
        config={"kind": "fixed-concurrency", "concurrency": 1},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="selection-1"),
    )
    ingestion.begin_trial(
        "run-1-trial-0002", "run-1", workload_kind="fixed-concurrency",
        config={"kind": "fixed-concurrency", "concurrency": 4},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="selection-2"),
    )
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE trials SET status='completed' WHERE trial_id='run-1-trial-0001'")
        connection.execute("UPDATE trials SET status='running' WHERE trial_id='run-1-trial-0002'")
        connection.executemany(
            "INSERT INTO logical_requests(request_id,trial_id,phase,source_request_id,outcome,offered_ns) "
            "VALUES(?,?,?,?,?,?)",
            (
                ("request-1", "run-1-trial-0002", "measured", "source-1", "success", 1),
                ("request-2", "run-1-trial-0002", "measured", "source-2", "success", 2),
                ("request-3", "run-1-trial-0002", "measured", "source-3", "failed", 3),
            ),
        )

    snapshot = _progress_snapshot(database, False)

    assert snapshot is not None
    assert snapshot.trial_number == 2
    assert snapshot.total == 1
    assert snapshot.workload["concurrency"] == 4
    assert (snapshot.done, snapshot.succeeded, snapshot.failed) == (3, 2, 1)
    assert snapshot.online_observation is None


def test_console_progress_renders_initial_values_instead_of_placeholders() -> None:
    from rich.progress import Progress

    with Progress(_RateColumn(), _CompletionColumn()) as progress:
        task_id = progress.add_task("Running", total=None, unit="request")
        task = progress.tasks[task_id]
        assert "0.00 request/s" in str(_RateColumn().render(task))
        assert "0/∞" in str(_CompletionColumn().render(task))


def test_progress_snapshot_reads_online_observation_envelope(tmp_path: Path) -> None:
    database = tmp_path / "progress-observation.db"
    result_database = ResultDatabase(database)
    ingestion = PersistedFactIngestion(result_database)
    ingestion.begin_run("run-1", effective_config={}, run_facts=run_facts())
    ingestion.begin_trial(
        "run-1-trial-0001",
        "run-1",
        workload_kind="fixed-concurrency",
        config={"kind": "fixed-concurrency", "concurrency": 2},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="selection-1"),
    )
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE trials SET status='running' WHERE trial_id='run-1-trial-0001'")
    observation = {
        "run_id": "run-1",
        "trial_id": "run-1-trial-0001",
        "phase": "measured",
        "process_rss_bytes": 1024.0,
        "process_cpu_percent": 12.5,
        "fd_utilization": 0.1,
        "event_loop_lag_ms": 0.5,
        "dispatch_lag_ms": 1.0,
        "in_flight": 2,
        "max_in_flight": 4,
        "feed_starvation_ms": 0.0,
        "connector_utilization": 0.25,
        "connection_acquisition_wait_ms": 0.0,
        "client_healthy": True,
        "failing_checks": [],
        "unavailable": {},
    }
    ingestion.patch_running_trial_diagnostics(
        "run-1-trial-0001", {"online_observation": observation}
    )

    snapshot = _progress_snapshot(database, False)

    assert snapshot is not None
    assert snapshot.online_observation == observation
    assert snapshot.online_observation["in_flight"] == 2
    assert snapshot.online_observation["client_healthy"] is True


def test_progress_snapshot_warmup_observation_keeps_unavailable(tmp_path: Path) -> None:
    database = tmp_path / "progress-warmup.db"
    result_database = ResultDatabase(database)
    ingestion = PersistedFactIngestion(result_database)
    ingestion.begin_run("run-1", effective_config={}, run_facts=run_facts())
    ingestion.begin_trial(
        "run-1-trial-0001",
        "run-1",
        workload_kind="fixed-concurrency",
        config={"kind": "fixed-concurrency", "concurrency": 1},
        projection_policy={"steady": STEADY_POLICY},
        trial_facts=trial_facts(selection_id="selection-1"),
    )
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE trials SET status='running' WHERE trial_id='run-1-trial-0001'")
    ingestion.patch_running_trial_diagnostics(
        "run-1-trial-0001",
        {
            "online_observation": {
                "run_id": "run-1",
                "trial_id": "run-1-trial-0001",
                "phase": "warmup",
                "max_in_flight": 1,
                "unavailable": {"process_rss_bytes": "warmup_phase"},
            }
        },
    )

    snapshot = _progress_snapshot(database, False)

    assert snapshot is not None
    assert snapshot.online_observation["phase"] == "warmup"
    assert snapshot.online_observation["unavailable"]["process_rss_bytes"] == "warmup_phase"


def test_console_report_shows_canonical_capacity_search() -> None:
    stream = StringIO()
    distribution = SimpleNamespace(
        mean=1.0,
        trimmed_mean_10pct=1.1,
        p1=0.1,
        p5=0.2,
        p10=0.3,
        p50=2.0,
        p90=3.0,
        p95=4.0,
        p99=5.0,
        maximum=6.0,
        minimum=0.5,
    )
    summary = SimpleNamespace(
        duration_s=1.0,
        total=2,
        offered=2,
        admitted=2,
        rejected=0,
        expired=0,
        attempts=3,
        retries=1,
        unmet_permits=4,
        succeeded=2,
        failed=0,
        request_throughput=2.0,
        goodput=SimpleNamespace(qualified=2, rate=2.0, percentage=100.0),
        mean_input_tokens=10.0,
        mean_output_tokens=5.0,
        total_prompt_tokens=20,
        total_completion_tokens=10,
        total_new_prompt_tokens=18,
        total_cached_tokens=2,
        input_token_throughput=20.0,
        new_prompt_throughput=18.0,
        cached_prompt_throughput=2.0,
        output_token_throughput=10.0,
        mean_output_throughput=7.5,
        total_token_throughput=30.0,
        ttft=distribution,
        tpot=distribution,
        itl=distribution,
        e2e=distribution,
        prefill_throughput=distribution,
        decode_throughput=distribution,
        avg_decoded_tokens_per_iter=3.94,
        approx_spec_acceptance_rate=0.746,
        window_metrics={
            "overall": {
                "offered": {"value": 2},
                "succeeded": {"value": 2},
                "failed": {"value": 0},
                "attempts": {"value": 3},
                "retries": {"value": 1},
                "success_rate": {"value": 1.0},
                "workload_rps": {"value": 2.0},
                "workload_cached_prompt": {"value": None},
                "goodput_rate": {"value": 2.0},
                "goodput_percentage": {"value": 1.0},
                "prefill_throughput": {"n": 2, "eligible_n": 2, "am": 1.0, "hm": 0.9},
                "decode_throughput": {"n": 2, "eligible_n": 2, "am": 1.0, "hm": 2.1},
            }
        },
        metric_point_metadata={
            "overall": {
                "workload_cached_prompt": {
                    "value": {
                        "availability": "unavailable",
                        "unavailable_reason": "cache_usage_unobservable",
                    }
                }
            }
        },
        window_metadata={"overall": {"available": True}},
    )
    result = SimpleNamespace(
        run_id="run-1",
        trials=(
            SimpleNamespace(
                trial_id="trial-1",
                summary=summary,
                workload=SimpleNamespace(kind="fixed-concurrency", concurrency=4),
            ),
        ),
        capacity_search=SimpleNamespace(
            maximum_acceptable_concurrency=4,
            tested=((1, True), (4, True), (8, False)),
        ),
    )
    config = SimpleNamespace(
        workload=SimpleNamespace(kind="fixed-concurrency", concurrency=2),
        trials=SimpleNamespace(search_method=SimpleNamespace(value="interpolated")),
    )

    print_console_report(
        result, config, Console(file=stream, width=140, color_system=None, force_terminal=False)
    )

    output = stream.getvalue()
    for title in (
        "Load Overview",
        "Latency & Throughput Statistics",
        "Request, Session, Cache & Concurrency",
    ):
        assert title in output
    assert "Prefill throughput" in output
    assert "Decode throughput" in output
    assert "HM" in output
    assert "2/2" in output
    assert "cache_usage_unobservable" in output
    assert (
        "Maximum acceptable concurrency: 4 | tested: 1=pass, 4=pass, 8=fail"
        in output
    )


def test_console_report_hides_empty_optional_sections() -> None:
    stream = StringIO()
    distribution = SimpleNamespace(
        mean=None,
        trimmed_mean_10pct=None,
        p1=None,
        p5=None,
        p10=None,
        p50=None,
        p90=None,
        p95=None,
        p99=None,
        maximum=None,
        minimum=None,
    )
    summary = SimpleNamespace(
        duration_s=10.0,
        total=1,
        succeeded=1,
        failed=0,
        request_throughput=0.1,
        goodput=SimpleNamespace(qualified=1, rate=0.1, percentage=100.0),
        mean_input_tokens=None,
        mean_output_tokens=None,
        total_prompt_tokens=None,
        total_completion_tokens=None,
        output_token_throughput=0.0,
        total_token_throughput=None,
        ttft=distribution,
        tpot=distribution,
        itl=distribution,
        e2e=distribution,
        prefill_throughput=distribution,
        decode_throughput=distribution,
    )
    result = SimpleNamespace(
        run_id="run-1",
        trials=(
            SimpleNamespace(
                trial_id="trial-1",
                summary=summary,
                workload=SimpleNamespace(kind="fixed-concurrency", concurrency=1),
            ),
        ),
        capacity_search=None,
    )

    print_console_report(
        result,
        SimpleNamespace(workload=SimpleNamespace(kind="fixed-concurrency", concurrency=1)),
        Console(file=stream, width=140, color_system=None, force_terminal=False),
    )

    output = stream.getvalue()
    assert "Load Overview" in output
    assert "Latency & Throughput Statistics" in output
    assert "Speculative Decoding" not in output
    assert "Time-window Throughput" not in output
    assert "Sessions started" not in output
    assert "Cache observable requests" not in output


def test_console_report_shows_session_metrics() -> None:
    stream = StringIO()
    distribution = SimpleNamespace(
        mean=10.0,
        trimmed_mean_10pct=9.5,
        p1=1.0,
        p5=2.0,
        p10=3.0,
        p50=8.0,
        p90=12.0,
        p95=13.0,
        p99=14.0,
        maximum=15.0,
        minimum=0.5,
    )
    summary = SimpleNamespace(
        duration_s=5.0,
        total=4,
        succeeded=4,
        failed=0,
        request_throughput=0.8,
        goodput=SimpleNamespace(qualified=4, rate=0.8, percentage=100.0),
        mean_input_tokens=10.0,
        mean_output_tokens=5.0,
        total_prompt_tokens=40,
        total_completion_tokens=20,
        output_token_throughput=4.0,
        total_token_throughput=12.0,
        ttft=distribution,
        tpot=distribution,
        itl=distribution,
        e2e=distribution,
        prefill_throughput=distribution,
        decode_throughput=distribution,
        sessions_started=3,
        sessions_completed=2,
        sessions_failed=1,
        session_success_rate=2 / 3,
        session_arrival_rate=0.6,
        session_duration=distribution,
        window_metrics={
            "overall": {
                "sessions_started": {"value": 3},
                "sessions_completed": {"value": 2},
                "sessions_failed": {"value": 1},
                "session_success_rate": {"value": 2 / 3},
                "session_duration": {"n": 3, "eligible_n": 3, "am": 10.0},
                "actual_active_sessions": {"value": 2.0},
            }
        },
        window_metadata={"overall": {"available": True}},
    )
    workload = SimpleNamespace(kind="fixed-active-sessions", active_sessions=2)
    result = SimpleNamespace(
        run_id="run-1",
        trials=(SimpleNamespace(trial_id="trial-1", summary=summary, workload=workload),),
        capacity_search=None,
    )

    print_console_report(
        result,
        SimpleNamespace(workload=workload),
        Console(file=stream, width=140, color_system=None, force_terminal=False),
    )

    output = stream.getvalue()
    assert "Request, Session, Cache & Concurrency" in output
    assert "Sessions completed" in output
    assert "66.67%" in output
    assert "Session duration" in output
    assert "Actual active sessions" in output
