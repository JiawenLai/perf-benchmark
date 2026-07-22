from __future__ import annotations

import json
import sqlite3
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from perf_benchmark.results.reporting.console import (
    _ProgressSnapshot,
    _print_run_plan,
    _progress_snapshot,
    _trial_heading,
    print_console_report,
)


def test_progress_snapshot_reads_current_trial_capacity_and_counts(tmp_path: Path) -> None:
    database = tmp_path / "progress.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE trials("
            "trial_id TEXT, run_id TEXT, status TEXT, workload_kind TEXT, "
            "workload_config_json TEXT, selection_manifest_json TEXT, started_at TEXT)"
        )
        connection.execute("CREATE TABLE request_results(trial_id TEXT, outcome TEXT)")
        connection.execute(
            "INSERT INTO trials VALUES(?,?,?,?,?,?,?)",
            (
                "run-1-trial-0001",
                "run-1",
                "completed",
                "fixed-concurrency",
                json.dumps({"kind": "fixed-concurrency", "concurrency": 1}),
                json.dumps({"rank_count": 100}),
                "2026-01-01 00:00:00",
            ),
        )
        connection.execute(
            "INSERT INTO trials VALUES(?,?,?,?,?,?,?)",
            (
                "run-1-trial-0002",
                "run-1",
                "running",
                "fixed-concurrency",
                json.dumps({"kind": "fixed-concurrency", "concurrency": 4}),
                json.dumps({"rank_count": 100}),
                "2026-01-01 00:01:00",
            ),
        )
        connection.executemany(
            "INSERT INTO request_results VALUES(?,?)",
            (
                ("run-1-trial-0002", "success"),
                ("run-1-trial-0002", "success"),
                ("run-1-trial-0002", "failed"),
            ),
        )

    snapshot = _progress_snapshot(database, False)

    assert snapshot is not None
    assert snapshot.trial_number == 2
    assert snapshot.total == 100
    assert snapshot.workload["concurrency"] == 4
    assert (snapshot.done, snapshot.succeeded, snapshot.failed) == (3, 2, 1)


def test_console_run_plan_and_trial_heading_show_current_capacity() -> None:
    stream = StringIO()
    console = Console(file=stream, width=120, color_system=None, force_terminal=False)
    config = SimpleNamespace(
        target=SimpleNamespace(
            base_url="http://127.0.0.1:8000",
            endpoint="/v1/chat/completions",
            model="model-a",
            protocol="openai-chat",
        ),
        dataset=SimpleNamespace(
            path="data.jsonl",
            format="jsonl",
            adapter="openai-messages",
            builder="independent",
        ),
        sampling=SimpleNamespace(
            selector="first",
            count=100,
            orderer="preserve",
        ),
        workload=SimpleNamespace(
            kind="fixed-concurrency",
            concurrency=4,
            duration_s=None,
        ),
        sweep=SimpleNamespace(
            auto_tune=False,
            concurrencies=(1, 4, 8),
            length_pairs=(),
        ),
        output=SimpleNamespace(
            save_local=True,
            remote_enabled=True,
            result_db="results/run.db",
        ),
    )
    _print_run_plan(config, console)
    console.print(
        _trial_heading(
            _ProgressSnapshot(
                run_id="run-1",
                trial_id="run-1-trial-0002",
                workload_kind="fixed-concurrency",
                workload={"kind": "fixed-concurrency", "concurrency": 4},
                selection={"rank_count": 100, "length_pair": None},
                trial_number=2,
                total=100,
                done=10,
                succeeded=10,
                failed=0,
            ),
            config,
            False,
        )
    )

    output = stream.getvalue()
    assert "Benchmark Plan" in output
    assert "model-a · openai-chat" in output
    assert "fixed-concurrency · concurrency=4" in output
    assert "3 trials · concurrency sweep" in output
    assert "local+remote · results/run.db" in output
    assert "Trial 2/3 · fixed-concurrency · concurrency=4 · 100 requests" in output


def test_console_report_shows_canonical_capacity_search() -> None:
    stream = StringIO()
    distribution = SimpleNamespace(
        mean=1.0, p50=2.0, p90=3.0, p95=4.0, p99=5.0, maximum=6.0, minimum=0.5
    )
    summary = SimpleNamespace(
        total=2, succeeded=2, request_throughput=2.0,
        goodput=SimpleNamespace(percentage=100.0), mean_input_tokens=10.0,
        mean_output_tokens=5.0, total_prompt_tokens=20, total_completion_tokens=10,
        output_token_throughput=10.0, total_token_throughput=30.0,
        ttft=distribution, tpot=distribution, itl=distribution, e2e=distribution,
        decode_throughput=distribution,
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
        sweep=SimpleNamespace(search_method=SimpleNamespace(value="interpolated")),
    )

    print_console_report(
        result, config, Console(file=stream, width=140, color_system=None, force_terminal=False)
    )

    output = stream.getvalue()
    for title in (
        "Performance Overview", "Latency Metrics (ms)",
        "Throughput Metrics (tok/s)", "Workload Throughput",
    ):
        assert title in output
    assert "E2EL" in output
    assert "Requests (success/total)" in output
    assert "fixed-concurrency / 4" in output
    assert "Prefill" in output
    assert "Harmonic mean (1 / mean TPOT)" in output
    assert "Speculative Decoding" in output
    assert "Decoded Tokens / Iter" in output
    assert "Maximum acceptable concurrency: 4 | method: interpolated | tested: 1=pass, 4=pass, 8=fail" in output
