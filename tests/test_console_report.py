from __future__ import annotations

import sqlite3
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from perf_benchmark.cli.commands.run_console import (
    _progress_snapshot,
)
from perf_benchmark.results.reporting.console import (
    print_console_report,
)
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.schema import ResultDatabase
from result_facts_support import run_facts, trial_facts


def test_progress_snapshot_reads_current_trial_capacity_and_counts(tmp_path: Path) -> None:
    database = tmp_path / "progress.db"
    result_database = ResultDatabase(database)
    ingestion = PersistedFactIngestion(result_database)
    ingestion.begin_run("run-1", effective_config={}, run_facts=run_facts())
    ingestion.begin_trial(
        "run-1-trial-0001", "run-1", workload_kind="fixed-concurrency",
        config={"kind": "fixed-concurrency", "concurrency": 1},
        trial_facts=trial_facts(selection_id="selection-1"),
    )
    ingestion.begin_trial(
        "run-1-trial-0002", "run-1", workload_kind="fixed-concurrency",
        config={"kind": "fixed-concurrency", "concurrency": 4},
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
        decode_throughput_harmonic_mean=2.1,
        avg_decoded_tokens_per_iter=3.94,
        approx_spec_acceptance_rate=0.746,
        workload_windows={
            "overall": {"rps": 2.0, "prompt": 20.0, "completion": 10.0, "total": 30.0}
        },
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
        "Trial Summary",
        "Token Volume & Throughput",
        "Latency Distribution",
        "Model Processing Throughput",
        "Time-window Throughput",
    ):
        assert title in output
    assert "E2EL" in output
    assert "2 succeeded / 0 failed / 2 total (100.0%)" in output
    assert "2 offered / 2 admitted / 0 rejected / 0 expired / 3 attempts / 1 retries" in output
    assert "4 unmet permits" in output
    assert "2/2 qualified · 2.00 req/s · 100.0%" in output
    assert "Concurrency" in output
    assert "Prefill (tok/s)" in output
    assert "Harmonic" in output
    assert "Speculative Decoding" in output
    assert "Decoded tokens / iteration" in output
    assert "74.6%" in output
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
        workload_windows={},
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
    assert "Speculative Decoding" not in output
    assert "Time-window Throughput" not in output
    assert "Session Summary" not in output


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
    assert "Session Summary" in output
    assert "2 completed / 1 failed / 3 started" in output
    assert "66.7%" in output
    assert "Session" in output
    assert "Active sessions" in output
