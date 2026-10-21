"""Real-clock calibration acceptance, separate from correctness and cleanup."""
import json
import os

import pytest

from benchmarks.client_overhead import calibrate

pytestmark = [
    pytest.mark.performance_guardrail,
    pytest.mark.skipif(
        os.getenv("PERF_BENCHMARK_PERFORMANCE_GUARDRAILS") != "1",
        reason="set PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1",
    ),
]


@pytest.mark.parametrize("concurrency,requests,limit_ms", [(1, 8, 1), (1000, 1000, 28)])
async def test_calibration_stays_within_local_p50_budgets(concurrency, requests, limit_ms):
    report = await calibrate([concurrency], requests=requests)
    details = json.dumps(report, indent=2)
    # Retain the complete report even when request validity or a timing gate fails.
    print(details)
    level = report["levels"][0]
    assert level["failed"] == 0, details
    assert level["client_ms"]["ttft"]["n"] == requests, details
    assert level["client_ms"]["itl"]["n"] == requests * 3, details
    assert level["performance_gate"]["passed"], details
    assert report["performance_passed"], details
    ttft_error = level["error_vs_schedule_ms"]["ttft"]["p50_ms"]
    itl_error = level["error_vs_schedule_ms"]["itl"]["p50_ms"]
    if concurrency == 1:
        assert abs(ttft_error) < limit_ms, details
    else:
        assert ttft_error < limit_ms, details
    assert abs(itl_error) < limit_ms, details
