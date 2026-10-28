"""Audit already-finished real-serving results without sending any HTTP request."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "benchmarks"))
from cross_tool_analyze import canonical  # noqa: E402
from cross_tool_compare import ROOTS  # noqa: E402
from cross_tool_runners.verify_ours import verify  # noqa: E402


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)


def sources(directory: Path, report: dict, source_patch: Path) -> dict:
    identities = {}
    locations = {**ROOTS, "ours": REPO, "sglang": REPO / ".scratch/real-serving-2026-10-28/sglang-source"}
    for tool, root in locations.items():
        head = git(root, "rev-parse", "HEAD")
        item = {"root": str(root), "head": head.stdout.decode().strip() if head.returncode == 0 else None,
                "source_identity": "git checkout" if head.returncode == 0 else "source snapshot; no Git metadata"}
        if head.returncode == 0:
            status = git(root, "status", "--porcelain=v1").stdout
            diff = git(root, "diff", "--binary", "HEAD").stdout
            item.update(dirty_status=status.decode(errors="replace").splitlines(),
                        dirty_diff_sha256=hashlib.sha256(diff).hexdigest(), dirty_diff_bytes=len(diff))
        native_manifests = {}
        for case in report["runs"]:
            if case["tool"] != tool:
                continue
            path = Path(case["directory"]) / "command.json"
            if not path.exists():
                continue
            command = json.loads(path.read_text())
            if tool == "aisbench":
                if not isinstance(command, list):
                    raise TypeError("AISBench command.json must contain its native argv list")
                continue
            manifest = command.get("source_files")
            if manifest is not None:
                native_manifests[case["id"]] = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
            if command.get("source_commit") is not None:
                item.setdefault("native_recorded_commits", {})[case["id"]] = command["source_commit"]
        item["per_case_native_source_manifest_sha256"] = native_manifests
        item["native_recorded_source_stable_across_cases"] = len(set(native_manifests.values())) <= 1 if native_manifests else None
        python = (REPO / ".venv/bin/python" if tool == "ours"
                  else REPO / f".scratch/real-serving-2026-10-28/env/{'guidellm' if tool == 'vllm' else tool}-env/bin/python")
        package = {"guidellm": "guidellm", "aiperf": "aiperf", "aisbench": "ais-bench-benchmark"}.get(tool)
        if package:
            result = subprocess.run([str(python), "-c", "import importlib.metadata; print(importlib.metadata.version(" + repr(package) + "))"], capture_output=True, text=True, check=False)
            item["installed_client_version"] = result.stdout.strip() if result.returncode == 0 else None
        else:
            item["installed_client_version"] = None
        identities[tool] = item
    result = {"captured_at_utc": datetime.now(timezone.utc).isoformat(),
              "capture_timing": "after matrix; per-case native source manifests were captured by adapters at execution time where available",
              "identities": identities,
              "perf_benchmark_source_patch": [{
            "path": str(source_patch), "sha256": digest(source_patch),
            "file_mtime_utc": datetime.fromtimestamp(source_patch.stat().st_mtime, timezone.utc).isoformat(),
            "timing_note": "Snapshot collection time is distinct from run start; use per-case source hashes to verify the executed source.",
        }]}
    write(directory / "source-identities.json", result)
    return result


def local_tokenizers(directory: Path) -> dict:
    """Compare the actual formal texts across existing local tokenizer versions."""
    task = REPO / ".scratch/real-serving-2026-10-28"
    code = """import hashlib, json, sys
from importlib.metadata import version
from transformers import AutoTokenizer
t = AutoTokenizer.from_pretrained(sys.argv[1], local_files_only=True)
prompts = json.load(open(sys.argv[2]))
content = [t.encode(text, add_special_tokens=False) for text in prompts]
templated = [t.encode(t.apply_chat_template([{'role': 'user', 'content': text}], tokenize=False,
    add_generation_prompt=True, enable_thinking=False), add_special_tokens=False) for text in prompts]
print(json.dumps({'transformers': version('transformers'), 'tokenizers': version('tokenizers'),
    'tokenizer_class': type(t).__name__, 'content_counts': list(map(len, content)),
    'templated_counts': list(map(len, templated)),
    'content_ids_sha256': hashlib.sha256(json.dumps(content).encode()).hexdigest(),
    'templated_ids_sha256': hashlib.sha256(json.dumps(templated).encode()).hexdigest()}))
"""
    rows = []
    for name in ("ours", "guidellm", "aiperf", "evalscope", "aisbench", "sglang"):
        python = REPO / ".venv/bin/python" if name == "ours" else task / f"env/{name}-env/bin/python"
        result = subprocess.run([str(python), "-c", code, str(task / "tokenizer"),
                                 str(task / "inputs-thinking-off/random.json")],
                                env=os.environ | {"USE_TORCH": "0", "USE_TF": "0", "USE_FLAX": "0"},
                                capture_output=True, text=True, check=False)
        rows.append({"environment": name, "returncode": result.returncode,
                     "result": json.loads(result.stdout) if result.returncode == 0 else None,
                     "stderr": result.stderr})
    value = {"scope": "actual formal random.json texts; exact copied tokenizer files; enable_thinking=false; no HTTP",
             "prompt_sha256": digest(task / "inputs-thinking-off/random.json"), "environments": rows,
             "all_content_ids_match": len({row["result"]["content_ids_sha256"] for row in rows if row["result"]}) == 1
                                      if all(row["returncode"] == 0 for row in rows) else None,
             "all_templated_ids_match": len({row["result"]["templated_ids_sha256"] for row in rows if row["result"]}) == 1
                                        if all(row["returncode"] == 0 for row in rows) else None}
    write(directory / "local-tokenizer-version-check.json", value)
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--source-patch", type=Path, required=True,
                        help="Exact tested source snapshot for this matrix; never inferred from engine name")
    args = parser.parse_args()
    directory = args.directory.resolve()
    source_patch = args.source_patch.resolve(strict=True)
    report = json.loads((directory / "report.json").read_text())
    if report["status"] in {"running", "preflighting"}:
        raise RuntimeError("wait for the fixed matrix to finish")
    formula_checks, rows, invalid_values = [], [], []
    for case in report["runs"]:
        path = Path(case["directory"])
        if case["tool"] == "ours" and (path / "raw-resultreader.json").exists():
            validation = verify(path)
            formula_checks.append({"case": case["id"], "passed": validation["passed"],
                                   "checks": len(validation["checks"]),
                                   "failed_checks": [item for item in validation["checks"] if not item["passed"]],
                                   "path": str(path / "fact-validation.json")})
        row = {key: case[key] for key in ("id", "tool", "workload", "concurrency", "repetition", "process_status", "measurement_status")}
        normalized = case.get("normalized_view")
        if normalized is not None:
            view = canonical(normalized)
            row["native_counts"] = view["counts"]
            row["metrics"] = {name: {key: metric.get(key) for key in ("value", "unit", "native_name", "availability")}
                              for name, metric in view["metrics"].items()}
            for name, metric in view["metrics"].items():
                value = metric.get("value")
                if isinstance(value, (int, float)) and (not math.isfinite(value) or value < 0 or ("throughput" in name and value <= 0)):
                    invalid_values.append({"case": case["id"], "metric": name, "native_value": value})
            row["metric_integrity"] = normalized.get("metric_integrity")
        else:
            row["native_counts"] = None
            row["metrics"] = None
            row["unavailable_reason"] = "no native final report; partial evidence is not substituted"
        rows.append(row)
    source_report = sources(directory, report, source_patch)
    tokenizer_report = local_tokenizers(directory)
    result = {"matrix_status": report["status"], "planned_cases": report["conditions"]["planned_case_count"],
              "recorded_cases": len(report["runs"]),
              "process_completed": sum(case["process_status"] == "completed" for case in report["runs"]),
              "measurement_passed": sum(case["measurement_status"] == "passed" for case in report["runs"]),
              "measurement_indeterminate": sum(case["measurement_status"] == "indeterminate" for case in report["runs"]),
              "measurement_failed": sum(case["measurement_status"] == "failed" for case in report["runs"]),
              "formula_audit": formula_checks, "formula_checks_total": sum(item["checks"] for item in formula_checks),
              "formula_checks_all_passed": all(item["passed"] for item in formula_checks),
              "invalid_native_metric_values": invalid_values,
              "source_manifest_stability": {tool: item["native_recorded_source_stable_across_cases"] for tool, item in source_report["identities"].items()},
              "local_tokenizer_version_check": {key: tokenizer_report[key] for key in ("all_content_ids_match", "all_templated_ids_match")},
              "rows": rows,
              "limitations": ["Every native Trial/repetition remains separate; metrics are not pooled across Trials.",
                              "No final request counts or metrics are invented for a cancelled case without a native report.",
                              "Independent ITL audit covers count and telescoping mean; individual interval quantiles/std are not persisted.",
                              "All-success cases do not validate nonzero failure/cancellation denominator behavior."]}
    write(directory / "independent-audit.json", result)
    print(json.dumps({key: result[key] for key in ("matrix_status", "recorded_cases", "process_completed", "measurement_passed", "measurement_indeterminate", "measurement_failed", "formula_checks_total", "formula_checks_all_passed", "invalid_native_metric_values")}))


if __name__ == "__main__":
    main()
