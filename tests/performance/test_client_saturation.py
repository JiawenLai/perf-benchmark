from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


pytestmark = [
    pytest.mark.performance_guardrail,
    pytest.mark.skipif(
        os.getenv("PERF_BENCHMARK_PERFORMANCE_GUARDRAILS") != "1",
        reason="set PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1",
    ),
]

# Acceptance policy belongs to this test, never to the runtime or benchmark CLI.
LOOP_LAG_P99_MAX_MS = 10.0
TARGET_CHUNK_RATIO_MIN = 0.95
FULL_TO_RAW_THROUGHPUT_MIN = 0.90
IN_FLIGHT_RATIO_MIN = 0.95
HOOK_TO_BASELINE_THROUGHPUT_MIN = 0.95
QUEUE_FULL_SAMPLE_RATIO_MAX = 0.10
SERVER_WRITE_GROWTH_RATIO_MAX = 1.50
SERVER_WRITE_GROWTH_TOLERANCE_MS = 0.20


def test_client_does_not_pollute_server_measurements() -> None:
    concurrency = int(os.getenv("PERF_BENCHMARK_GUARDRAIL_CONCURRENCY", "1000"))
    warmup = float(os.getenv("PERF_BENCHMARK_GUARDRAIL_WARMUP", "5"))
    duration = float(os.getenv("PERF_BENCHMARK_GUARDRAIL_DURATION", "20"))
    chunks = int(os.getenv("PERF_BENCHMARK_GUARDRAIL_CHUNKS", "64"))
    rate = float(os.getenv("PERF_BENCHMARK_GUARDRAIL_RATE", "20"))
    assert min(concurrency, warmup, duration, chunks, rate) > 0

    root = Path(__file__).parents[2]
    completed = subprocess.run(
        [
            sys.executable,
            str(root / "benchmarks" / "client_saturation.py"),
            "--scenario",
            "all",
            "--concurrency",
            str(concurrency),
            "--warmup",
            str(warmup),
            "--duration",
            str(duration),
            "--chunks",
            str(chunks),
            "--rate",
            str(rate),
            "--json",
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    results = {
        record["scenario"]: record
        for line in completed.stdout.splitlines()
        if line.strip()
        for record in (json.loads(line),)
    }
    assert set(results) == {"raw", "single", "multi", "full", "hook"}

    for name, result in results.items():
        assert result["loop_lag_p99_ms"] <= LOOP_LAG_P99_MAX_MS, name
        assert result["target_pct"] >= TARGET_CHUNK_RATIO_MIN, name
        assert (
            result["average_in_flight"]
            >= concurrency * IN_FLIGHT_RATIO_MIN
        ), name
        for queue in result["queue_peaks"]:
            ratio = result["queue_full_ratios"].get(queue, 0.0)
            assert ratio <= QUEUE_FULL_SAMPLE_RATIO_MAX, f"{name}:{queue}"

        early = result["server_write_early_average_ms"]
        late = result["server_write_late_average_ms"]
        assert early is not None and late is not None, name
        assert late <= (
            early * SERVER_WRITE_GROWTH_RATIO_MAX
            + SERVER_WRITE_GROWTH_TOLERANCE_MS
        ), name

    assert "payload" not in results["single"]["queue_peaks"]
    assert "payload" not in results["hook"]["queue_peaks"]
    assert {"metrics", "saver"} <= results["full"]["queue_peaks"].keys()

    assert (
        results["full"]["chunks_s"]
        >= results["raw"]["chunks_s"] * FULL_TO_RAW_THROUGHPUT_MIN
    )
    assert (
        results["hook"]["chunks_s"]
        >= results["single"]["chunks_s"] * HOOK_TO_BASELINE_THROUGHPUT_MIN
    )
