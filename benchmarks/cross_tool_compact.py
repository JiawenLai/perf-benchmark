"""Extract small research summaries from ignored local cross-tool run artifacts."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from ollama_report import counts, load_cases, metric, request_usage_audit


REPO = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mock_summary(root):
    source = root / "comparison.json"
    comparison = read(source)
    pairs, unavailable = [], []
    for pair in comparison["comparisons"]:
        checks = pair["checks"]
        result = Counter("passed" if check.get("pass") is True else "failed" if check.get("pass") is False
                         else "not_comparable" for check in checks)
        pairs.append({"id": pair["id"], "ours_id": pair["ours_id"], "checks": len(checks), **result})
        unavailable.extend({"id": pair["id"], **check} for check in checks if check.get("pass") is None)
    totals = {name: sum(pair.get(name, 0) for pair in pairs)
              for name in ("checks", "passed", "failed", "not_comparable")}
    return {
        "experiment": "controlled-six-tool-mock-2026-10-13",
        "source": {"path": str(source.relative_to(REPO)), "sha256": digest(source),
                   "source_snapshots_sha256": digest(root / "source-snapshots.json"),
                   "raw_artifacts": "local_only_not_versioned"},
        "run_count": len(comparison["runs"]), "comparison_count": len(pairs),
        "checks": totals, "tolerances": comparison["tolerances"], "comparisons": pairs,
        "failed_checks": comparison["failures"], "not_comparable_checks": unavailable,
        "runs": [{
            **{key: run.get(key) for key in ("id", "tool", "case", "repetition", "requests", "concurrency",
                                            "stream", "status", "eligible_for_comparison", "independent_facts_verified")},
            "server_counts": run.get("server_counts"), "native_counts": run.get("native", {}).get("counts"),
        } for run in comparison["runs"]],
        "repository_validation": read(root / "validation.json"),
    }


def ollama_summary(root):
    cases, excluded = load_cases(root, False)
    entries = []
    for (tool, concurrency), case in sorted(cases.items()):
        directory, manifest, native = case["directory"], case["manifest"], case["normalized"]
        audit = request_usage_audit(tool, directory, 8, 1024, 256)
        if not audit["passed"]:
            raise ValueError(f"{manifest['id']}: invalid per-request usage")
        metrics = {name: {statistic: metric(tool, native, name, statistic) for statistic in ("mean", "p99")}
                   for name in ("ttft_ms", "tpot_ms", "itl_ms", "e2e_ms")}
        metrics.update({name: metric(tool, native, name)
                        for name in ("duration", "request_throughput", "output_token_throughput")})
        row = {"id": manifest["id"], "tool": tool, "concurrency": concurrency, "status": manifest["status"],
               "counts": counts(tool, native), "metrics": metrics,
               "usage_audit": {key: audit[key] for key in audit if key not in {"source"}},
               "manifest_sha256": digest(directory / "run-manifest.json"),
               "normalized_sha256": digest(directory / "normalized.json"),
               "harness_command_sha256": digest(directory / "harness-command.json")}
        facts = directory / "fact-validation.json"
        if facts.is_file():
            value = read(facts)
            row["independent_fact_checks"] = {"passed": value["passed"], "count": len(value["checks"]),
                                              "failed": sum(check["passed"] is False for check in value["checks"])}
            row["client_request_overlap"] = read(directory / "request-overlap.json")
        entries.append(row)
    tokenizer = read(root / "metadata/tokenizer-manifest.json")
    sources = read(root / "metadata/tool-source-manifest.json")
    return {
        "experiment": "ollama-six-tool-1k-256-2026-10-13",
        "raw_artifacts": "local_only_not_versioned",
        "source_index_sha256": digest(root / "runs/experiment-results.json"),
        "workload": read(root / "workload/workload-manifest.json"),
        "backend": read(root / "metadata/backend-manifest.json"),
        "tokenizer": {key: tokenizer[key] for key in ("model_digest", "model_details", "ollama_template",
                                                       "ollama_parameters", "hf_repo", "hf_revision", "validation")},
        "tool_sources": [{
            **{key: tool[key] for key in ("tool", "github", "git_head", "git_available", "key_source_files_sha256")},
            "launch_fingerprints": [{key: launch.get(key) for key in ("source_commit", "source_manifest_sha256")}
                                    for launch in tool["per_launch_source_identity"]],
        } for tool in sources["tools"]],
        "cases": entries,
        "excluded_attempts": [{key: row.get(key) for key in ("id", "tool", "status", "reason", "counts")}
                              for row in excluded],
        "repository_validation": read(root / "verification.json"),
        "metric_boundaries": [
            "Latency means and P99 retain the native timing boundaries and quantile algorithms described in the Markdown report.",
            "GuideLLM output token throughput uses its native token timeline, not overall-window token count divided by duration.",
            "ITL describes output events, not individual tokens. Our independent checks cover its telescoping mean/count, not its standard deviation or quantiles.",
            "This is a derived research summary; exact reconstruction requires the local raw artifacts and their recorded hashes.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports-root", type=Path, default=REPO / "benchmarks/reports")
    parser.add_argument("--output-dir", type=Path, default=REPO / "docs/research/evidence")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summaries = {
        "cross-tool-mock-accuracy-2026-10-13.json": mock_summary(args.reports_root / "cross-tool-mock-2026-10-13"),
        "ollama-six-tool-1k-256-2026-10-13.json": ollama_summary(args.reports_root / "ollama-cross-tool-2026-10-13"),
    }
    for name, summary in summaries.items():
        path = args.output_dir / name
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        print(json.dumps({"output": str(path), "bytes": path.stat().st_size}))


if __name__ == "__main__":
    main()
