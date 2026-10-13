"""Record the actual local source identity used by the serving comparison."""

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


PROJECTS = {
    "evalscope": ("evalscope", "https://github.com/modelscope/evalscope"),
    "aisbench": ("benchmark", "https://github.com/aisbench/benchmark"),
    "guidellm": ("guidellm-main", "https://github.com/vllm-project/guidellm"),
    "aiperf": ("aiperf-main", "https://github.com/ai-dynamo/aiperf"),
    "vllm": ("vllm-main", "https://github.com/vllm-project/vllm"),
}
KEY_FILES = {
    "evalscope": [
        "evalscope/perf/main.py", "evalscope/perf/benchmark.py",
        "evalscope/perf/core/http_client.py", "evalscope/perf/core/metrics_consumer.py",
        "evalscope/perf/utils/benchmark_util.py", "evalscope/perf/utils/db_util.py",
        "evalscope/perf/plugin/api/openai_api.py", "evalscope/perf/plugin/api/default_api.py",
        "evalscope/perf/plugin/datasets/line_by_line.py",
    ],
    "aisbench": [
        "ais_bench/benchmark/cli/main.py", "ais_bench/benchmark/cli/task_manager.py",
        "ais_bench/benchmark/models/api_models/vllm_custom_api_chat.py",
        "ais_bench/benchmark/models/api_models/base_api.py", "ais_bench/benchmark/models/output.py",
        "ais_bench/benchmark/calculators/default_perf_metric_calculator.py",
        "ais_bench/benchmark/calculators/base_perf_metric_calculator.py",
        "ais_bench/benchmark/summarizers/default_perf.py",
        "ais_bench/benchmark/tasks/openicl_api_infer.py", "ais_bench/benchmark/tasks/utils.py",
        "ais_bench/benchmark/utils/config/message_constants.py",
    ],
}


def git(root: Path, *args: str) -> str | None:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def safe_remote(value: str | None) -> str | None:
    if value and "://" in value:
        parsed = urlsplit(value)
        return urlunsplit((parsed.scheme, parsed.hostname or "", parsed.path, "", ""))
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=Path("/Users/zcw/Desktop/workspace"))
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    records = []
    for tool, (directory, github) in PROJECTS.items():
        root = (args.workspace / directory).resolve()
        top = git(root, "rev-parse", "--show-toplevel")
        is_checkout = top is not None and Path(top).resolve() == root
        status = git(root, "status", "--porcelain", "--untracked-files=no") if is_checkout else None
        files = {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in KEY_FILES.get(tool, [])}
        recorded = []
        for command in sorted(args.runs.glob(f"{tool}-c*/command.json")):
            value = json.loads(command.read_text())
            if isinstance(value, dict) and "source_identity" in value:
                recorded.append({"command": str(command), **{
                    key: value[key] for key in ("source_commit", "source_identity", "source_files", "source_manifest_sha256", "dependencies") if key in value
                }})
        records.append({
            "tool": tool, "github": github, "root": str(root),
            "git_head": git(root, "rev-parse", "HEAD") if is_checkout else None,
            "git_origin": safe_remote(git(root, "remote", "get-url", "origin")) if is_checkout else None,
            "tracked_dirty_paths": status.splitlines() if status is not None else None,
            "git_available": is_checkout, "key_source_files_sha256": files,
            "per_launch_source_identity": recorded,
        })
    document = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "capture_phase": "final local source snapshot after the measured runs",
        "boundary": "Git HEAD does not identify uncommitted source. EvalScope/AISBench hashes cover the listed entrypoint, HTTP and metric files; they are a final snapshot, not a pre-run capture. Other tool identities were recorded in per-launch command files. Upstream source files were not edited by this experiment.",
        "tools": records,
    }
    args.output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"output": str(args.output), "tools": len(records), "key_files": sum(len(row["key_source_files_sha256"]) for row in records)}))


if __name__ == "__main__":
    main()
