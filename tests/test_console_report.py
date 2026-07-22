from __future__ import annotations

from io import StringIO
from types import SimpleNamespace

from rich.console import Console

from perf_benchmark.console_report import print_console_report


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
