"""Paired Trace off/on and four Grafana timeline queries; retains every sample."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.observation import compare, guard_errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--chunks", type=int, default=64)
    parser.add_argument("--rate", type=float, default=80)
    parser.add_argument("--sample-rate", type=float, default=.01)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--duration", type=float, default=10)
    parser.add_argument("--warmup", type=float, default=3)
    args = parser.parse_args()
    if args.rounds < 5 or args.output.exists():
        parser.error("requires at least five paired rounds and a new output file")
    root = Path(__file__).resolve().parents[1]
    measured = ("benchmarks/client_saturation.py", "benchmarks/client_saturation_server.go", "benchmarks/observation.py",
                "benchmarks/results_refresh.py", "perf_benchmark/app/results/http.py",
                "perf_benchmark/app/results/service.py", "perf_benchmark/app/results/queries.py",
                "perf_benchmark/app/results/projections.py",
                "perf_benchmark/pipeline/results/metrics.py", "perf_benchmark/plugins/saver/sqlite/__init__.py",
                "perf_benchmark/integrations/observation_export.py", "perf_benchmark/app/observe.py",
                "perf_benchmark/plugins/saver/sqlite/schema.py", "benchmarks/request_timeline.py")
    report = {"command": sys.argv, "rounds": [], "comparisons": [],
              "measured_source_sha256": {path: sha256((root / path).read_bytes()).hexdigest() for path in measured}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for repetition in range(args.rounds):
        variants = ["trace-off", "trace-on", "timeline"]
        variants = variants[repetition % 3:] + variants[:repetition % 3]
        if repetition % 2:
            variants.reverse()
        for variant in variants:
            command = [sys.executable, str(root / "benchmarks/client_saturation.py"),
                       "--scenario", "full", "--transport", "native-rust", "--observation",
                       "--concurrency", str(args.concurrency), "--chunks", str(args.chunks),
                       "--rate", str(args.rate), "--warmup", str(args.warmup),
                       "--duration", str(args.duration), "--repetitions", "1", "--json",
                       "--trace-sample-rate", str(args.sample_rate)]
            if variant != "trace-off":
                command.append("--trace")
            if variant == "timeline":
                command.append("--results-refresh")
            result = subprocess.run(command, cwd=root, env={**os.environ, "PYTHONPATH": str(root)},
                                    capture_output=True, text=True,
                                    timeout=args.warmup + args.duration + 2 * args.chunks / args.rate + 90)
            rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
            record: dict[str, Any] = rows[0] if len(rows) == 1 else {"fatal": "invalid benchmark output"}
            record.update(variant=variant, round=repetition + 1, concurrency=args.concurrency,
                          chunks=args.chunks, exit_code=result.returncode, stderr=result.stderr[-8000:])
            record["guards"] = guard_errors(record)
            report["rounds"].append(record)
            args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps({key: record.get(key) for key in
                              ("variant", "round", "guards", "requests_s", "ttft_p99_ms")}), flush=True)
    report["comparisons"] = compare(report["rounds"], (("trace-off", "trace-on"), ("trace-on", "timeline")))
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["comparisons"], indent=2))
    return int(any(row["verdict"] != "passed" for row in report["comparisons"]))


if __name__ == "__main__":
    raise SystemExit(main())
