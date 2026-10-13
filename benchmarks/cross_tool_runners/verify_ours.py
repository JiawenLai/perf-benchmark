"""Independently recompute our formal metrics from exported request timestamps.

Reads raw-resultreader.json and per-request.json, writes fact-validation.json,
and never modifies native or normalized benchmark results. No production metric
code is imported. ITL mean/count are checked by telescoping event spans; its
standard deviation and quantiles cannot be reconstructed from these exports.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import fmean, stdev
from typing import Any


LATENCIES = {
    "ttft": "ttft_ms", "tpot": "tpot_ms", "e2e": "e2e_ms",
    "time_to_last_output": "time_to_last_output_ms", "response_drain": "response_drain_ms",
}
QUANTILES = {"p1": 0.01, "p5": 0.05, "p10": 0.1, "p50": 0.5,
             "p90": 0.9, "p95": 0.95, "p99": 0.99}


def _latencies(row: dict[str, Any]) -> dict[str, float | None]:
    request = row["measurements"]["request"]
    start = request.get("started_ns")
    first = request.get("first_output_ns")
    last = request.get("last_output_ns")
    end = request.get("response_completed_ns")
    streaming = request.get("response_mode") == "stream"
    text = request.get("output_kind") == "text"
    tokens = row["usage"].get("completion_tokens")
    e2e = (end - start) / 1e6 if start is not None and end is not None else None
    return {
        "ttft": (first - start) / 1e6 if streaming and text and first is not None and start is not None else None,
        "tpot": (last - first) / 1e6 / (tokens - 1)
        if streaming and text and request.get("output_event_count", 0) >= 2
        and first is not None and last is not None and last > first
        and isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 1 else None,
        "e2e": e2e,
        "time_to_last_output": (last - start) / 1e6
        if streaming and last is not None and start is not None else e2e
        if request.get("response_mode") == "non_stream" else None,
        "response_drain": (end - last) / 1e6
        if streaming and last is not None and end is not None and end >= last else None,
    }


def verify(output_dir: Path) -> dict[str, Any]:
    raw = json.loads((output_dir / "raw-resultreader.json").read_text(encoding="utf-8"))
    requests = json.loads((output_dir / "per-request.json").read_text(encoding="utf-8"))
    metrics = raw["overall_metrics"]
    window = next(item for item in raw["windows"] if item["window"] == "overall")
    start, end = window["start_ns"], window["end_ns"]
    duration = (end - start) / 1e9
    checks = []

    def check(name, actual, expected, *, tolerance=1e-9, unit=None):
        valid = actual == expected if actual is None or expected is None or tolerance == 0 else (
            math.isfinite(actual) and math.isfinite(expected) and abs(actual - expected) <= tolerance
        )
        checks.append({"name": name, "passed": valid, "actual": actual,
                       "expected": expected, "absolute_tolerance": tolerance, "unit": unit})

    def metric(name, statistic, *, milliseconds=False):
        record = metrics[name]
        metadata = record["statistic_metadata"][statistic]
        value = record["statistics"][statistic]
        if milliseconds:
            unit = metadata["unit"]
            if unit not in {"s", "ms"}:
                raise ValueError(f"unexpected latency unit for {name}.{statistic}: {unit}")
            return value * 1000 if value is not None and unit == "s" else value
        return value

    native_rows = {row["turn_id"]: row for row in raw["turns"]}
    exported_rows = {row["turn_id"]: row for row in requests}
    check("request_export_row_count", len(requests), len(raw["turns"]), tolerance=0)
    check("request_export_unique_count", len(exported_rows), len(requests), tolerance=0)
    check("request_identity_count", len(exported_rows), len(native_rows), tolerance=0)
    check("request_identities", sorted(exported_rows), sorted(native_rows), tolerance=0)
    changed_facts = [identity for identity, row in native_rows.items() if identity in exported_rows
                     and (exported_rows[identity]["status"] != row["status"]
                          or exported_rows[identity]["usage"] != row["usage"]
                          or exported_rows[identity]["request"] != row["measurements"]["request"])]
    check("per_request_preserved_facts", len(changed_facts), 0, tolerance=0)
    if changed_facts:
        checks[-1]["mismatched_turn_ids"] = changed_facts
    cohort = [row for row in native_rows.values()
              if row["measurements"]["request"].get("started_ns") is not None
              and start <= row["measurements"]["request"]["started_ns"] < end]
    succeeded = [row for row in cohort if row["status"] == "succeeded"]
    completed = [row for row in native_rows.values() if row["status"] == "succeeded"
                 and row["measurements"]["request"].get("response_completed_ns") is not None
                 and start <= row["measurements"]["request"]["response_completed_ns"] < end]
    derived = {row["turn_id"]: _latencies(row) for row in succeeded}
    for native_name, exported_name in LATENCIES.items():
        values = [item[native_name] for item in derived.values() if item[native_name] is not None]
        ordered = sorted(values)
        check(f"{native_name}.n", metric(native_name, "n"), len(values), tolerance=0, unit="samples")
        check(f"{native_name}.am", metric(native_name, "am", milliseconds=True),
              fmean(values) if values else None, unit="ms")
        check(f"{native_name}.std", metric(native_name, "std", milliseconds=True),
              stdev(values) if len(values) > 1 else None, unit="ms")
        for statistic, fraction in QUANTILES.items():
            expected = ordered[math.ceil(len(ordered) * fraction) - 1] if ordered else None
            check(f"{native_name}.{statistic}", metric(native_name, statistic, milliseconds=True), expected, unit="ms")
        errors = []
        for identity, item in derived.items():
            actual = exported_rows[identity]["metrics"][exported_name]["value"]
            expected = item[native_name]
            if actual is None or expected is None:
                if actual != expected:
                    errors.append({"turn_id": identity, "actual": actual, "expected": expected})
            elif abs(actual - expected) > 1e-9:
                errors.append({"turn_id": identity, "actual": actual, "expected": expected})
        check(f"{native_name}.per_request_mismatches", len(errors), 0, tolerance=0)
        if errors:
            checks[-1]["mismatches"] = errors

    intervals = 0
    spans_ms = []
    for row in succeeded:
        request = row["measurements"]["request"]
        count = request.get("output_event_count", 0)
        first, last = request.get("first_output_ns"), request.get("last_output_ns")
        if request.get("response_mode") == "stream" and request.get("output_kind") == "text" and count >= 2:
            if first is None or last is None:
                raise ValueError("multiple content events require first and last output timestamps")
            intervals += count - 1
            spans_ms.append((last - first) / 1e6)
    check("itl.n", metric("itl", "n"), intervals, tolerance=0, unit="samples")
    check("itl.am", metric("itl", "am", milliseconds=True),
          math.fsum(spans_ms) / intervals if intervals else None, unit="ms")

    def tokens(name):
        values = [row["usage"].get(name) for row in completed]
        return sum(values) if all(isinstance(value, int) and not isinstance(value, bool)
                                  and value >= 0 for value in values) else None

    prompt, completion = tokens("prompt_tokens"), tokens("completion_tokens")
    for name, unit in {
        "window_duration": "s", "workload_rps": "req/s",
        "workload_prompt": "tok/s", "workload_completion": "tok/s", "workload_total": "tok/s",
        "total_prompt_tokens": "tokens", "total_completion_tokens": "tokens",
    }.items():
        check(f"{name}.unit", metrics[name]["statistic_metadata"]["value"]["unit"], unit, tolerance=0)
    check("admitted", metric("admitted", "value"), len(cohort), tolerance=0, unit="requests")
    for status, name in (("succeeded", "succeeded"), ("failed", "failed"), ("cancelled", "cancelled")):
        check(name, metric(name, "value"), sum(row["status"] == status for row in cohort), tolerance=0, unit="requests")
    check("total_prompt_tokens", metric("total_prompt_tokens", "value"), prompt, tolerance=0, unit="tokens")
    check("total_completion_tokens", metric("total_completion_tokens", "value"), completion, tolerance=0, unit="tokens")
    check("window.duration_s", window["duration_s"], duration, tolerance=1e-12, unit="s")
    check("window_duration", metric("window_duration", "value"), duration, tolerance=1e-12, unit="s")
    check("workload_rps", metric("workload_rps", "value"), len(completed) / duration, tolerance=1e-12, unit="req/s")
    check("workload_prompt", metric("workload_prompt", "value"), prompt / duration if prompt is not None else None,
          tolerance=1e-12, unit="tok/s")
    check("workload_completion", metric("workload_completion", "value"),
          completion / duration if completion is not None else None, tolerance=1e-12, unit="tok/s")
    check("workload_total", metric("workload_total", "value"),
          (prompt + completion) / duration if prompt is not None and completion is not None else None,
          tolerance=1e-12, unit="tok/s")
    report = {
        "run_id": raw["run_id"], "window": "overall", "passed": all(item["passed"] for item in checks),
        "method": "independent Python standard-library calculation from original integer nanosecond facts",
        "inputs": ["raw-resultreader.json", "per-request.json"],
        "request_cohort_size": len(cohort), "successful_cohort_size": len(succeeded),
        "statistics_contract": {"std": "sample (ddof=1)", "quantiles": "discrete inverse empirical CDF"},
        "itl_limitation": "Only telescoping mean/count are independently checked; individual intervals, std and quantiles are not persisted",
        "checks": checks,
    }
    (output_dir / "fact-validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dirs", type=Path, nargs="+")
    args = parser.parse_args()
    passed = True
    for directory in args.output_dirs:
        result = verify(directory.resolve())
        failures = [item["name"] for item in result["checks"] if not item["passed"]]
        print(json.dumps({"output_dir": str(directory), "passed": result["passed"], "failures": failures}))
        passed &= result["passed"]
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
