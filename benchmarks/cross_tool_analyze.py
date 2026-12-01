"""Summarize preserved native metrics; never rewrite measurements to align them."""

from __future__ import annotations

import argparse
import gzip
import json
import math
from pathlib import Path

METRICS = ("ttft_ms", "e2e_ms", "tpot_ms", "itl_ms", "request_throughput", "output_token_throughput")
SCALAR_THROUGHPUT_FIELDS = {
    "request_throughput": "request_throughput_rps",
    "output_token_throughput": "output_token_throughput_tps",
}


def canonical(data: dict) -> dict:
    if "counts" in data:
        metrics = data.get("metrics") or {}
        corrected = {}
        for name, source in SCALAR_THROUGHPUT_FIELDS.items():
            metric = metrics.get(name) or {}
            if metric.get("native_name") == source:
                value = metric.get("value")
                # Earlier flat reports copied this scalar into all four statistics.
                if value is not None and metric.get("stats") == dict.fromkeys(("am", "p50", "p90", "p99"), value):
                    corrected[name] = {**metric, "stats": {"value": value}}
        if corrected:
            return {**data, "metrics": {**metrics, **corrected}}
        return data
    counts = {target: data.get(source) for target, source in {"submitted": "requests_total", "succeeded": "requests_succeeded", "failed": "requests_failed", "input_tokens": "input_tokens_total", "output_tokens": "output_tokens_total"}.items()}
    mapping = {"ttft_ms": "ttft_mean_ms", "e2e_ms": "e2e_mean_ms", "tpot_ms": "tpot_mean_ms", "itl_ms": "itl_mean_ms", **SCALAR_THROUGHPUT_FIELDS}
    metrics = {}
    for target, source in mapping.items():
        value = data.get(source)
        if value is None:
            continue
        if target in SCALAR_THROUGHPUT_FIELDS:
            stats = {"value": value}
        else:
            stats = {"am": value}
            for p in (50, 90, 99):
                key = source.replace("_mean_ms", f"_p{p}_ms")
                if key in data:
                    stats[f"p{p}"] = data[key]
        metrics[target] = {"value": value, "unit": "ms" if target.endswith("_ms") else "req/s" if target == "request_throughput" else "tok/s", "stats": stats, "native_name": source}
    return {"tool": data["tool"], "counts": counts, "metrics": metrics, "definitions": data.get("definitions", {})}


def percentile(metric: dict, p: int) -> float | None:
    stats = metric.get("stats", {})
    if f"p{p}" in stats:
        return stats[f"p{p}"]
    native = metric.get("native_statistics", {})
    scale = metric.get("scale_to_comparison_unit", 1)
    if f"p{p}" in native.get("percentiles", {}):
        return native["percentiles"][f"p{p}"] * scale
    if f"p{p}" in native:
        return native[f"p{p}"] * scale
    keys = [key for key in native if key.startswith(f"p{p}_") and key.endswith("_ms")]
    return native[keys[0]] * scale if len(keys) == 1 else None


def main() -> None:
    from cross_tool_compare import expected_service_failure

    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--normalize-native", action="store_true")
    args = parser.parse_args()
    runs = []
    for directory in sorted(args.directory.iterdir()):
        manifest = directory / "run-manifest.json"
        if not manifest.is_file():
            continue
        run = json.loads(manifest.read_text())
        normalized = directory / "normalized.json"
        if args.normalize_native and run["status"] == "completed" and run["tool"] in {"guidellm", "aiperf", "vllm"}:
            from cross_tool_runners.normalize_clients import normalize
            normalized.write_text(json.dumps(normalize(run["tool"], directory), indent=2) + "\n")
        if normalized.is_file():
            run["native"] = canonical(json.loads(normalized.read_text()))
        ledger = directory / "server-ledger.json.gz"
        if ledger.is_file():
            with gzip.open(ledger, "rt") as file:
                records = [record for record in json.load(file)["records"] if not record["probe"]]
            success = [record for record in records if record["status"] == 200 and record["content_ms"]]
            gaps = [b - a for record in success for a, b in zip(record["content_ms"], record["content_ms"][1:])]
            def mean(values):
                return sum(values) / len(values) if values else None
            run["server_send_means_ms"] = {"first": mean([r["content_ms"][0] for r in success]), "last": mean([r["content_ms"][-1] for r in success]), "json": mean([r["last_json_ms"] for r in success]), "done": mean([r["done_ms"] for r in success]), "content_gap": mean(gaps)}
            run["workload_verified_from_ledger"] = bool(records) and all(r["prompt"].split() == ["A"] * 32 and r["requested_tokens"] == 8 and r["stream"] == run["stream"] for r in records)
        runs.append(run)
    for run in runs:
        run["expected_request_failures"] = False
        if run["tool"] == "ours" and run["case"] == "failure" and run.get("returncode") == 1 and "native" in run:
            formal = json.loads((args.directory / run["id"] / "raw-resultreader.json").read_text())
            counts = run["native"]["counts"]
            run["expected_request_failures"] = expected_service_failure(formal, counts, run["server_counts"], run["requests"])
        fact_validation = args.directory / run["id"] / "fact-validation.json"
        run["independent_facts_verified"] = json.loads(fact_validation.read_text())["passed"] if fact_validation.is_file() else None
        run["eligible_for_comparison"] = (run["status"] == "completed" or run["expected_request_failures"]) and "native" in run and run.get("server_counts", {}).get("measured") == run["requests"] and (run["tool"] != "ours" or run["independent_facts_verified"] is True)
    ours = {(r["case"], r["repetition"]): r for r in runs if r["tool"] == "ours" and r["eligible_for_comparison"]}
    comparisons = []
    for run in runs:
        if run["tool"] == "ours" or not run["eligible_for_comparison"]:
            continue
        reference = ours.get((run["case"], run["repetition"]))
        if reference is None:
            continue
        checks = []
        expected = run["server_counts"]
        counts = run["native"]["counts"]
        for key, target in (("submitted", "measured"), ("succeeded", "succeeded"), ("failed", "failed")):
            checks.append({"metric": key, "ours": reference["native"]["counts"].get(key), "external": counts.get(key), "server": expected[target], "pass": counts.get(key) == reference["native"]["counts"].get(key) == expected[target]})
        for key, tokens in (("input_tokens", run["profile"]["input_tokens"]), ("output_tokens", run["profile"]["output_tokens"])):
            checks.append({"metric": key, "ours": reference["native"]["counts"].get(key), "external": counts.get(key), "server_success_tokens": expected["succeeded"] * tokens, "pass": counts.get(key) == reference["native"]["counts"].get(key) == expected["succeeded"] * tokens})
        # Empty frames and delayed tails intentionally violate metric equivalence;
        # retain their native values for diagnosis, never apply a baseline gate.
        if run["case"] in {"s1", "s4"}:
            for name in METRICS:
                if name == "output_token_throughput" and run["tool"] == "guidellm":
                    checks.append({"metric": name, "comparable": False, "reason": "GuideLLM output-token window starts at first token; our workload window starts before first output"})
                    continue
                left = reference["native"]["metrics"].get(name, {})
                right = run["native"]["metrics"].get(name, {})
                a, b = left.get("value"), right.get("value")
                if a is None or b is None or not math.isfinite(a) or not math.isfinite(b):
                    checks.append({"metric": name, "comparable": False, "reason": "native metric unavailable"})
                    continue
                tolerance = max(10.0, abs(a) * 0.05) if name.endswith("_ms") else max(0.1, abs(a) * 0.05)
                checks.append({"metric": name, "ours": a, "external": b, "difference": abs(a-b), "tolerance": tolerance, "pass": abs(a-b) <= tolerance})
                if name.endswith("_ms"):
                    for p in (50, 90, 99):
                        a_p, b_p = percentile(left, p), percentile(right, p)
                        if a_p is not None and b_p is not None:
                            tolerance_p = max(10.0, abs(a_p) * 0.05) if p == 50 else max(20.0, abs(a_p) * 0.10)
                            checks.append({"metric": f"{name}_p{p}", "ours": a_p, "external": b_p, "difference": abs(a_p-b_p), "tolerance": tolerance_p, "pass": abs(a_p-b_p) <= tolerance_p, "quantile_algorithms_differ": True})
        comparisons.append({"id": run["id"], "ours_id": reference["id"], "checks": checks})
    missing_native = [r["id"] for r in runs if r["status"] == "completed" and "native" not in r]
    result = {"runs": runs, "comparisons": comparisons, "missing_native": missing_native, "failures": [{"id": c["id"], **check} for c in comparisons for check in c["checks"] if check.get("pass") is False], "tolerances": {"latency_mean_and_median": "max(10ms, 5% of ours)", "latency_p90_p99": "max(20ms, 10% of ours)", "throughput": "max(0.1, 5% of ours), matching baseline cohort/window only", "counts_tokens": "exact"}}
    path = args.directory / "comparison.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"output": str(path), "runs": len(runs), "compared": len(comparisons), "failed_checks": len(result["failures"])}))


if __name__ == "__main__":
    main()
