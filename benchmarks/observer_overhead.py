"""Paired Trace off / construct / export experiment on the production request path.

The independent Go fixture supplies known usage and paced output events. This
measures client overhead, not inference-server tracing or GPU interference.
--request-rates is an open-loop offered request rate; --output-rate is the
fixture's output-event rate per request. Calibrate the highest offered rate
against the client's capacity before treating it as a saturation experiment.
"""

import argparse
import json
import math
import os
from pathlib import Path
from random import Random
import signal
from statistics import median
import subprocess
import sys


VARIANTS = ("off", "construct", "export")
LIMITS = {
    "started_requests_s": (-1.0, 1.0),
    "requests_s": (-1.0, None),
    "ttft_p99_ms": (None, 2.0),
    "tpot_p99_ms": (None, 2.0),
    "e2e_p99_ms": (None, 2.0),
    "cpu_seconds": (None, 5.0),
}


def invalid_reasons(row):
    reasons = [name for name in ("fatal", "failed", "cancelled", "accuracy_errors", "observation_degraded")
               if row.get(name)]
    if row.get("exit_code", 0):
        reasons.append("subprocess_failed")
    if not row.get("formal_result_claim"):
        reasons.append("formal_path_not_used")
    scheduling, records = row.get("trial_scheduling"), row.get("formal_records_after")
    if (not isinstance(scheduling, dict) or not isinstance(records, dict) or any(
            type(scheduling.get(name)) is not int or type(records.get(column)) is not int
            or scheduling[name] != records[column]
            for name, column in (("admitted_sessions", "sessions"), ("completed_sessions", "terminal_sessions")))):
        reasons.append("formal_session_coverage_missing_or_mismatch")
    validity = row.get("trial_validity")
    if not isinstance(validity, dict) or validity.get("status") != "pass":
        reasons.append("load_not_qualified")
    if any(row.get("writer_errors", {}).values()):
        reasons.append("writer_errors")
    if row.get("cleanup", {}).get("errors"):
        reasons.append("cleanup_errors")
    lag = row.get("loop_lag_p99_ms")
    if lag is None or not math.isfinite(lag) or lag > 10:
        reasons.append("loop_lag_p99_gt_10ms_or_missing")
    error = row.get("request_rate_error_percent")
    if error is None or not math.isfinite(error) or abs(error) > 1:
        reasons.append("offered_request_rate_missed")
    summary = (row.get("output_diagnostics") or {}).get("observer")
    if not summary or not summary.get("complete"):
        reasons.append("observer_incomplete")
    elif summary.get("trace_dropped", 0) or summary.get("trace_export_failures", 0):
        reasons.append("trace_loss")
    if row.get("trace_mode") in {"observe", "debug"}:
        if not row.get("trace_sample_rate", 0):
            reasons.append("sampling_disabled")
        if not summary or not summary.get("trace_processed_spans", 0):
            reasons.append("no_sampled_spans_processed")
        if not summary or not summary.get("trace_processed_request_spans", 0):
            reasons.append("no_request_spans_processed")
        if row.get("trace_export") and (not summary or not summary.get("trace_exported_spans", 0)):
            reasons.append("no_spans_exported")
        if row.get("trace_export"):
            receiver = row.get("trace_receiver") or {}
            if receiver.get("status") != "matched":
                reasons.append("trace_receiver_" + ("mismatch" if receiver.get("status") == "mismatch" else "unavailable"))
    if (row.get("output_diagnostics") or {}).get("dropped", 0):
        reasons.append("output_diagnostic_loss")
    return reasons


def comparisons(rows):
    groups = {}
    for row in rows:
        groups.setdefault(row["offered_request_rate"], {}).setdefault(row["round"], {})[row["variant"]] = row
    results = []
    for rate, rounds in groups.items():
        for reference, candidate in (("off", "construct"), ("construct", "export"), ("off", "export")):
            invalid, deltas, regressions, uncertain = [], {}, [], []
            pairs = []
            for repetition, variants in sorted(rounds.items()):
                if reference not in variants or candidate not in variants:
                    invalid.append(f"round-{repetition}:missing_variant")
                    continue
                pairs.append((variants[reference], variants[candidate]))
            if len(pairs) < 5:
                invalid.append("fewer_than_five_pairs")
            for left, right in pairs:
                for row in (left, right):
                    invalid.extend(f"{row['variant']}:round-{row['round']}:{reason}"
                                   for reason in invalid_reasons(row))
                for field in ("first_body_sha256", "fixture_sha256"):
                    a = left.get(field) or left.get("environment", {}).get(field)
                    b = right.get(field) or right.get("environment", {}).get(field)
                    if not a or a != b:
                        invalid.append(f"round-{left['round']}:different_or_missing_{field}")
            for metric, (lower, upper) in LIMITS.items():
                changes = []
                for left, right in pairs:
                    a, b = left.get(metric), right.get(metric)
                    if (type(a) not in (int, float) or type(b) not in (int, float)
                            or not math.isfinite(a) or not math.isfinite(b) or a <= 0 or b <= 0):
                        invalid.append(f"round-{left['round']}:missing_or_invalid_{metric}")
                    else:
                        changes.append((b / a - 1) * 100)
                if not changes:
                    continue
                estimates = sorted(median(Random(seed).choices(changes, k=len(changes))) for seed in range(2000))
                interval, value = [estimates[50], estimates[1949]], median(changes)
                deltas[metric] = {"round_percent_changes": changes, "median_percent_change": value,
                                  "bootstrap_95pct_interval": interval, "limits_percent": [lower, upper]}
                if (lower is not None and value < lower) or (upper is not None and value > upper):
                    regressions.append(metric)
                if any(bound is not None and interval[0] <= bound <= interval[1] for bound in (lower, upper)):
                    uncertain.append(metric)
            lag_deltas = [b["loop_lag_p99_ms"] - a["loop_lag_p99_ms"] for a, b in pairs
                          if a.get("loop_lag_p99_ms") is not None and b.get("loop_lag_p99_ms") is not None]
            results.append({"offered_request_rate": rate, "reference": reference, "candidate": candidate,
                            "pairs": len(pairs), "deltas": deltas,
                            "loop_lag_p99_delta_ms": median(lag_deltas) if lag_deltas else None,
                            "verdict": "inconclusive" if invalid or uncertain else "regression" if regressions else "passed",
                            "invalid": sorted(set(invalid)), "uncertainty": uncertain, "regressions": regressions})
    return results


def run_case(command, root, timeout):
    """A timed-out round owns and stops its entire fixture/observer process group."""
    with subprocess.Popen(command, cwd=root, env={**os.environ, "PYTHONPATH": str(root)},
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            raise
        return process.returncode, stdout, stderr


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--request-rates", type=float, nargs="+", default=[20, 500])
    parser.add_argument("--concurrency", type=int, default=64)
    parser.add_argument("--chunks", type=int, default=8)
    parser.add_argument("--output-rate", type=float, default=200)
    parser.add_argument("--trace-mode", choices=("observe", "debug"), default="observe")
    parser.add_argument("--sample-rate", type=float, default=.01)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--warmup", type=float, default=2)
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--otlp-endpoint", help="OTLP backend base URL; otherwise the independent Go sink")
    args = parser.parse_args(argv)
    if args.rounds < 5 or args.chunks < 2 or args.concurrency < 1:
        parser.error("require at least five paired rounds, two output tokens and positive concurrency")
    if (len(set(args.request_rates)) != len(args.request_rates)
            or any(not math.isfinite(rate) or rate <= 0 for rate in args.request_rates)
            or any(not math.isfinite(value) or value <= 0 for value in (args.duration, args.warmup, args.output_rate))):
        parser.error("require unique positive request rates and positive finite durations/output rate")
    if not math.isfinite(args.sample_rate) or not 0 < args.sample_rate <= 1:
        parser.error("sample-rate must be finite and in (0,1] to exercise the Trace export path")
    if args.output.exists():
        parser.error("output exists; choose a new report path")
    root = Path(__file__).resolve().parents[1]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {"command": sys.argv, "scope": "client production execution + metrics + SQLite + observer; independent Go fixture",
              "load_semantics": {"request_rates": "open-loop offered requests/s; claims cover only the selected rates", "output_rate": "fixture output events/s/request",
                                 "capacity": "highest offered rate requires independent capacity calibration"},
              "observation_baseline": "basic observer enabled in every variant; comparisons isolate incremental Trace cost",
              "cpu_gate": "main benchmark process CPU-seconds relative increase <=5% in an identical measurement duration",
              "settings": vars(args) | {"output": str(args.output)}, "rounds": [], "comparisons": []}
    for rate in args.request_rates:
        for repetition in range(args.rounds):
            order = list(VARIANTS[repetition % 3:] + VARIANTS[:repetition % 3])
            if repetition % 2:
                order.reverse()
            for variant in order:
                mode = "benchmark" if variant == "off" else args.trace_mode
                command = [sys.executable, str(root / "benchmarks/client_saturation.py"), "--scenario", "full",
                           "--identity-mode", "prepared",
                           "--observation", "--trace-mode", mode, "--trace-sample-rate", str(args.sample_rate),
                           "--request-rate", str(rate), "--concurrency", str(args.concurrency), "--chunks", str(args.chunks),
                           "--rate", str(args.output_rate), "--warmup", str(args.warmup), "--duration", str(args.duration),
                           "--repetitions", "1", "--json"]
                if variant == "construct":
                    command.append("--no-trace-export")
                if variant == "export" and args.otlp_endpoint:
                    command.extend(["--otlp-endpoint", args.otlp_endpoint])
                try:
                    code, stdout, stderr = run_case(command, root,
                                                   args.duration + args.warmup + args.chunks / args.output_rate + 120)
                    values = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
                    row = values[0] if len(values) == 1 and isinstance(values[0], dict) else {"fatal": "invalid subprocess output"}
                    row.update(exit_code=code, stderr=stderr[-4000:])
                except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
                    row = {"fatal": type(exc).__name__, "exit_code": 1}
                row.update(variant=variant, round=repetition + 1, offered_request_rate=rate)
                row["guards"] = invalid_reasons(row)
                report["rounds"].append(row)
                args.output.write_text(json.dumps(report, indent=2) + "\n")
                print(f"RPS={rate:g} round={repetition + 1} {variant}: {row['guards'] or 'measured'}", flush=True)
    report["comparisons"] = comparisons(report["rounds"])
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    for result in report["comparisons"]:
        print(f"RPS={result['offered_request_rate']:g} {result['reference']}->{result['candidate']}: {result['verdict']}")
    return int(any(result["verdict"] != "passed" for result in report["comparisons"]))


if __name__ == "__main__":
    raise SystemExit(main())
