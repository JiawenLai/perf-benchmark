"""CLI: scrape Chassis Observation Exposition for Load Engine self-observation."""

from __future__ import annotations

import argparse
import time
import urllib.error
import urllib.request


_MVP_GAUGES = (
    ("perf_benchmark_in_flight", "in_flight"),
    ("perf_benchmark_max_in_flight", "max_in_flight"),
    ("perf_benchmark_process_rss_bytes", "process_rss_bytes"),
    ("perf_benchmark_dispatch_lag_ms", "dispatch_lag_ms"),
    ("perf_benchmark_feed_starvation_ms", "feed_starvation_ms"),
    ("perf_benchmark_client_healthy", "client_healthy"),
)


def add_observe_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:9108/metrics",
        help="Observation Exposition scrape URL (must already be enabled on the Run)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="refresh interval seconds; <=0 prints once and exits",
    )


def scrape_observation(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=2.0) as response:
            return response.read().decode()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise RuntimeError(
            "observation exposition is not reachable at "
            f"{url!r}; enable quality.observation_exposition on the running benchmark "
            f"({error})"
        ) from error


def _metric_value(body: str, name: str) -> str | None:
    prefix = f"{name} "
    for line in body.splitlines():
        if line.startswith(prefix) and "{" not in line.split(" ", 1)[0]:
            return line.split(" ", 1)[1].strip()
        if line.startswith(f"{name}{{"):
            return line.split(" ", 1)[1].strip()
    return None


def _print_mvp(body: str) -> None:
    run_id = trial = phase = ""
    for line in body.splitlines():
        if line.startswith("perf_benchmark_run_info{"):
            run_id = line[line.find("run_id=") + 8 :].split('"', 2)[0]
        if line.startswith("perf_benchmark_trial_info{"):
            trial = line[line.find("trial_id=") + 10 :].split('"', 2)[0]
            if "phase=" in line:
                phase = line[line.find("phase=") + 7 :].split('"', 2)[0]
    rows = [
        f"run={run_id or 'n/a'} trial={trial or 'n/a'} phase={phase or 'n/a'}",
        "-" * 48,
    ]
    for metric, label in _MVP_GAUGES:
        value = _metric_value(body, metric)
        rows.append(f"{label:24} {value if value is not None else 'n/a'}")
    finished = [
        line
        for line in body.splitlines()
        if line.startswith("perf_benchmark_attempts_finished_total")
    ]
    rows.append("-" * 48)
    rows.extend(finished or ["perf_benchmark_attempts_finished_total n/a"])
    dropped = _metric_value(body, "perf_benchmark_telemetry_dropped_total")
    rows.append(f"{'telemetry_dropped':24} {dropped if dropped is not None else 'n/a'}")
    print("\n".join(rows), flush=True)


def run_observe(args: argparse.Namespace) -> int:
    interval = float(args.interval)
    while True:
        body = scrape_observation(args.url)
        _print_mvp(body)
        if interval <= 0:
            return 0
        time.sleep(interval)


def add_observe_parser(subparsers) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "observe",
        help="scrape Chassis Observation Exposition (/metrics) for Load Engine self-observation",
    )
    add_observe_arguments(parser)
    return parser
