"""Three-way process-isolated paired observation comparison; retains every round.

Example: python benchmarks/observation.py --baseline /tmp/baseline-source --output /tmp/observation.json
The baseline must be a clean source snapshot from before this change. Each subprocess
uses its own harness and sets PYTHONPATH explicitly so API changes and editable installs
cannot silently select current code. Harness changes must be reviewed for identical load
and measurement semantics; both harness and server hashes are retained in each round.
"""

import argparse
import json
import os
from pathlib import Path
from random import Random
from statistics import median
import subprocess
import sys
from typing import Any


def guard_errors(record):
    errors = [name for name in ("fatal", "failed", "cancelled", "accuracy_errors") if record.get(name)]
    if record.get("loop_lag_p99_ms") is None or record["loop_lag_p99_ms"] > 10:
        errors.append("loop_lag_p99_gt_10ms")
    if record.get("average_in_flight", 0) < record.get("concurrency", 1) * .95:
        errors.append("in_flight_below_95pct")
    if any(record.get("writer_errors", {}).values()):
        errors.append("writer_errors")
    if record.get("results_refresh", {}).get("errors"):
        errors.append("results_refresh_errors")
    if (record.get("trace_mode") == "debug" and record.get("trace_sample_rate") == 1
            and record.get("results_refresh")
            and not record["results_refresh"].get("max_timeline_outputs")):
        errors.append("timeline_without_output_samples")
    if record.get("observation_degraded"):
        errors.append("observation_degraded")
    counts = record.get("server", {}).get("write_count", [])
    totals = record.get("server", {}).get("write_ms", [])
    if len(counts) != 2 or min(counts) <= 0:
        errors.append("insufficient_server_samples")
    elif totals[1] / counts[1] > totals[0] / counts[0] * 1.5 + .2:
        errors.append("server_write_growth")
    return errors


def compare(rows, pairs_to_compare=(("baseline", "off"), ("baseline", "on"), ("off", "on"))):
    grouped = {}
    for row in rows:
        grouped.setdefault((row["concurrency"], row["chunks"]), {}).setdefault(row["round"], {})[row["variant"]] = row
    output = []
    for (concurrency, chunks), rounds in grouped.items():
        for reference, candidate in pairs_to_compare:
            pairs = [(value[reference], value[candidate]) for value in rounds.values()]
            deltas = {}
            uncertain = []
            invalid = [f"{value['variant']}:round-{value['round']}:{','.join(value['guards'])}"
                       for pair in pairs for value in pair if value["guards"]]
            for metric in ("requests_s", "ttft_p99_ms", "e2e_p99_ms"):
                values = []
                for a, b in pairs:
                    if not a.get(metric) or b.get(metric) is None:
                        invalid.append(f"missing_{metric}")
                        continue
                    values.append((b[metric] / a[metric] - 1) * 100)
                bootstrap = sorted(median(Random(seed).choices(values, k=len(values))) for seed in range(2000)) if values else []
                interval = [bootstrap[50], bootstrap[1949]] if bootstrap else None
                threshold = -1 if metric == "requests_s" else 2
                if interval and interval[0] <= threshold <= interval[1]:
                    uncertain.append(f"{metric}: paired-median bootstrap interval crosses threshold")
                deltas[metric] = {
                    "round_percent_changes": values, "median_percent_change": median(values) if values else None,
                    "bootstrap_95pct_interval": interval,
                }
            passed = not invalid and (
                deltas["requests_s"]["median_percent_change"] >= -1
                and deltas["ttft_p99_ms"]["median_percent_change"] <= 2
                and deltas["e2e_p99_ms"]["median_percent_change"] <= 2
            )
            output.append({
                "concurrency": concurrency, "chunks": chunks, "reference": reference,
                "candidate": candidate, "pairs": len(pairs), "deltas": deltas,
                "verdict": "inconclusive" if invalid or uncertain else "passed" if passed else "regression",
                "invalid": invalid, "uncertainty": uncertain,
            })
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--dashboard", action="store_true", help="compare current none/basic/dashboard modes")
    parser.add_argument("--workbench", action="store_true", help="retain Grafana workload and add bounded React workbench queries")
    parser.add_argument("--tui", action="store_true", help="compare basic observer with an isolated Rich TUI")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[32, 256, 1000])
    parser.add_argument("--chunks", type=int, nargs="+", default=[64, 256])
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--round-offset", type=int, default=0)
    parser.add_argument("--warmup", type=float, default=5)
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument("--rate", type=float, default=20)
    args = parser.parse_args()
    if args.rounds < 5 or args.round_offset < 0:
        parser.error("at least five paired rounds and a nonnegative round offset are required")
    root = Path(__file__).resolve().parents[1]
    if not (args.dashboard or args.tui or args.workbench) and args.baseline is None:
        parser.error("--baseline is required unless --dashboard is selected")
    baseline = args.baseline.resolve() if args.baseline else root
    if not (args.dashboard or args.tui or args.workbench) and (baseline == root or not (baseline / "benchmarks/client_saturation.py").is_file()):
        parser.error("baseline must be a separate pre-change source tree")
    if args.output.exists():
        parser.error("output already exists; choose a new report path")
    fixture = "benchmarks/client_saturation_server.go"
    if (baseline / fixture).read_bytes() != (root / fixture).read_bytes():
        parser.error("baseline and candidate must use the identical server fixture")
    report = {"baseline": str(baseline), "candidate": str(root), "command": sys.argv, "rounds": [], "comparisons": []}
    for concurrency in args.concurrency:
        for chunks in args.chunks:
            for repetition in range(args.round_offset, args.round_offset + args.rounds):
                variants = (["none", "basic", "dashboard", "workbench"] if args.workbench else ["basic", "tui"] if args.tui else
                            ["none", "basic", "dashboard"] if args.dashboard else ["baseline", "off", "on"])
                shift = repetition % len(variants)
                variants = variants[shift:] + variants[:shift]
                if repetition % 2:
                    variants.reverse()
                for variant in variants:
                    source = baseline if variant == "baseline" or (args.workbench and variant != 'workbench') else root
                    command = [
                        sys.executable, str(source / "benchmarks/client_saturation.py"),
                        "--scenario", "full", "--concurrency", str(concurrency),
                        "--chunks", str(chunks), "--rate", str(args.rate), "--warmup", str(args.warmup),
                        "--duration", str(args.duration), "--repetitions", "1", "--json",
                        *(["--observation"] if variant in {"on", "basic", "dashboard", "tui", "workbench"} else []),
                        *(["--results-refresh"] if variant == "dashboard" else []),
                        *(["--live-tui"] if variant == "tui" else []),
                        *(["--workbench-refresh"] if variant == "workbench" else []),
                    ]
                    completed = subprocess.run(
                        command, cwd=source, env={**os.environ, "PYTHONPATH": str(source)},
                        capture_output=True, text=True, timeout=args.warmup + args.duration + 2 * chunks / args.rate + 90,
                    )
                    values = [json.loads(line) for line in completed.stdout.splitlines() if line.startswith("{")]
                    record: dict[str, Any] = values[0] if len(values) == 1 else {"fatal": "invalid benchmark output"}
                    record.update(variant=variant, round=repetition + 1, concurrency=concurrency, chunks=chunks,
                                  exit_code=completed.returncode, stderr=completed.stderr[-8000:])
                    record["guards"] = guard_errors(record)
                    report["rounds"].append(record)
                    args.output.write_text(json.dumps(report, indent=2) + "\n")
                    print(f"C={concurrency} chunks={chunks} round={repetition + 1} {variant}: {record['guards'] or 'measured'}", flush=True)
    if args.workbench:
        pairs = (("none", "basic"), ("none", "dashboard"), ("basic", "dashboard"),
                 ("none", "workbench"), ("basic", "workbench"), ("dashboard", "workbench"))
    elif args.tui:
        pairs = (("basic", "tui"),)
    elif args.dashboard:
        pairs = (("none", "basic"), ("none", "dashboard"), ("basic", "dashboard"))
    else:
        pairs = (("baseline", "off"), ("baseline", "on"), ("off", "on"))
    report["comparisons"] = compare(report["rounds"], pairs)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["comparisons"], indent=2))
    return int(any(value["verdict"] != "passed" for value in report["comparisons"]))


if __name__ == "__main__":
    raise SystemExit(main())
