"""Run real benchmark tools sequentially against one controlled OpenAI server.

The mock's send ledger is evidence of its schedule, not a replacement for native
client measurements. Native reports and commands are retained without rewriting.
"""

from __future__ import annotations

import argparse
import gzip
import json
import random
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS = ("ours", "vllm", "evalscope", "aisbench", "guidellm", "aiperf")
ROOTS = {
    "vllm": Path("/Users/zcw/Desktop/workspace/vllm-main"),
    "evalscope": Path("/Users/zcw/Desktop/workspace/evalscope"),
    "aisbench": Path("/Users/zcw/Desktop/workspace/benchmark"),
    "guidellm": Path("/Users/zcw/Desktop/workspace/guidellm-main"),
    "aiperf": Path("/Users/zcw/Desktop/workspace/aiperf-main"),
}


def control(base: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def expected_service_failure(formal: dict, counts: dict, server: dict, count: int) -> bool:
    failures = [attempt for attempt in formal["attempts"] if attempt["status"] == "failed"]
    return (
        formal["run"]["status"] == "failed"
        and formal["run"]["error"] == "HTTP 500: upstream request rejected"
        and bool(formal["trials"])
        and all(trial["execution_status"] == "succeeded" for trial in formal["trials"])
        and len(formal["attempts"]) == count
        and len(failures) == count // 5
        and all(attempt["error_origin"] == "service" and attempt["measurements"]["http_status"] == 500 for attempt in failures)
        and counts.get("submitted") == server["measured"] == count
        and counts.get("succeeded") == server["succeeded"] == count * 4 // 5
        and counts.get("failed") == server["failed"] == count // 5
        and counts.get("cancelled") == server["cancelled"] == 0
    )


def command(tool: str, env_root: Path, base: str, output: Path, count: int, concurrency: int, stream: bool) -> list[str]:
    common = ["--base-url", base, "--tokenizer", str(env_root / "tokenizer")]
    stream_arg = "--stream" if stream else "--no-stream"
    if tool in {"evalscope", "aisbench"}:
        return [str(env_root / f"{tool}-env/bin/python"), str(REPO / "benchmarks/cross_tool_runners/evalscope_aisbench.py"), "--tool", tool, "--root", str(ROOTS[tool]), *common, "--output", str(output), "--count", str(count), "--concurrency", str(concurrency), stream_arg]
    if tool in {"guidellm", "aiperf"}:
        return [str(env_root / f"{tool}-env/bin/python"), str(REPO / "benchmarks/cross_tool_runners/guidellm_aiperf.py"), "--tool", tool, *common, "--output-dir", str(output), "--requests", str(count), "--concurrency", str(concurrency), stream_arg]
    if tool == "ours":
        return [str(REPO / ".venv/bin/python"), str(REPO / "benchmarks/cross_tool_runners/ours.py"), *common, "--output-dir", str(output), "--requests", str(count), "--concurrency", str(concurrency), stream_arg]
    return [str(env_root / "guidellm-env/bin/python"), str(REPO / "benchmarks/cross_tool_runners/vllm.py"), "--source-root", str(ROOTS[tool]), *common, "--output-dir", str(output), "--requests", str(count), "--concurrency", str(concurrency)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--env-root", type=Path, default=Path("/tmp/perf-benchmark-cross-tools-2026-10-13"))
    parser.add_argument("--output", type=Path, default=REPO / "benchmarks/reports/cross-tool-mock-2026-10-13")
    parser.add_argument("--tools", nargs="+", choices=TOOLS, default=list(TOOLS))
    parser.add_argument("--cases", nargs="+", choices=["s1", "s4", "nonstream", "role", "usage-tail", "done-tail", "failure", "first-two", "usage-truth"], default=["s1", "s4"])
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--start-repetition", type=int, default=1)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    all_results = []
    for repetition in range(args.start_repetition, args.start_repetition + args.repetitions):
        for case in args.cases:
            order = list(args.tools)
            random.Random(20261013 + repetition * 17 + args.cases.index(case)).shuffle(order)
            for tool in order:
                run_id = f"{tool}-{case}-r{repetition}"
                output = args.output / run_id
                output.mkdir(parents=True, exist_ok=False)
                stream = case != "nonstream"
                count = 40 if case in {"s1", "s4"} else 20
                concurrency = 4 if case in {"s4", "nonstream", "failure", "usage-truth"} else 1
                profile = {"id": run_id, "ttft_ms": 180, "gap_ms": 40, "input_tokens": 32, "output_tokens": 8, "probe_requests": 1 if tool == "vllm" else 0}
                if case == "role":
                    profile.update(role_frame=True, finish_frame=True, usage_separate=True)
                if case == "usage-tail":
                    profile.update(usage_separate=True, usage_tail_ms=120)
                if case == "done-tail":
                    profile.update(done_tail_ms=120)
                if case == "failure":
                    profile.update(fail_every=5)
                if case == "first-two":
                    profile.update(first_chunk_tokens=2)
                if case == "usage-truth":
                    # Model-side usage includes implicit chat-template tokens that
                    # are absent from the shared client-side tokenizer estimate.
                    profile.update(input_tokens=64)
                result = {"id": run_id, "tool": tool, "case": case, "repetition": repetition, "requests": count, "concurrency": concurrency, "stream": stream, "profile": profile}
                if tool == "vllm" and not stream:
                    result.update(status="unsupported", reason="official chat benchmark request function only implements streaming SSE")
                else:
                    control(args.base_url, "/control/runs", profile)
                    argv = command(tool, args.env_root, args.base_url + f"/runs/{run_id}/v1", output, count, concurrency, stream)
                    (output / "harness-command.json").write_text(json.dumps(argv, indent=2) + "\n")
                    print(f"START {run_id} requests={count} concurrency={concurrency}", flush=True)
                    started = time.monotonic()
                    with (output / "harness.log").open("w") as log:
                        try:
                            completed = subprocess.run(argv, cwd=REPO, stdout=log, stderr=subprocess.STDOUT, timeout=300)
                            result.update(status="completed" if completed.returncode == 0 else "failed", returncode=completed.returncode)
                        except subprocess.TimeoutExpired:
                            result.update(status="failed", reason="client timeout after 300 seconds")
                    result["wall_seconds"] = time.monotonic() - started
                    ledger = control(args.base_url, f"/control/runs/{run_id}")
                    with gzip.open(output / "server-ledger.json.gz", "wt") as file:
                        json.dump(ledger, file, separators=(",", ":"))
                    records = [r for r in ledger["records"] if not r["probe"]]
                    result["server_counts"] = {"measured": len(records), "probes": len(ledger["records"]) - len(records), "succeeded": sum(r["status"] == 200 and not r["cancelled"] for r in records), "failed": sum(r["status"] != 200 for r in records), "cancelled": sum(r["cancelled"] for r in records)}
                    expected_failures = count // 5 if case == "failure" else 0
                    if len(records) != count or result["server_counts"]["failed"] != expected_failures or result["server_counts"]["cancelled"]:
                        result.update(status="failed", reason="server request cardinality or terminal status differs from prescribed workload")
                    identity_ok = all(r["prompt"].split() == ["A"] * 32 and r["requested_tokens"] == 8 and r["stream"] == stream for r in records)
                    output_ok = all(sum(r["chunk_tokens"]) == 8 for r in records if r["status"] == 200)
                    result["workload_verified"] = identity_ok and output_ok
                    if not result["workload_verified"]:
                        result.update(status="failed", reason="request or response identity differs from prescribed workload")
                    raw_path = output / "raw-resultreader.json"
                    if tool == "ours" and case == "failure" and result.get("returncode") == 1 and raw_path.is_file():
                        formal = json.loads(raw_path.read_text())
                        counts_path = output / "normalized.json"
                        native = json.loads(counts_path.read_text()) if counts_path.is_file() else {}
                        counts = native.get("counts", {})
                        if result["workload_verified"] and expected_service_failure(formal, counts, result["server_counts"], count):
                            result.update(status="completed", native_run_status="failed", expected_request_failures=True)
                    if result["status"] == "completed" and tool in {"guidellm", "aiperf", "vllm"}:
                        normalize_argv = [sys.executable, str(REPO / "benchmarks/cross_tool_runners/normalize_clients.py"), "--tool", tool, "--directory", str(output), "--output", str(output / "normalized.json")]
                        with (output / "normalization.log").open("w") as log:
                            normalized = subprocess.run(normalize_argv, cwd=REPO, stdout=log, stderr=subprocess.STDOUT, timeout=30)
                        if normalized.returncode:
                            result.update(status="failed", reason="native report normalization failed; original report retained")
                    if result["status"] == "completed":
                        native_path = output / "normalized.json"
                        if not native_path.is_file():
                            result.update(status="failed", reason="native report missing")
                        else:
                            native = json.loads(native_path.read_text())
                            native_counts = native.get("counts", {"submitted": native.get("requests_total"), "succeeded": native.get("requests_succeeded"), "failed": native.get("requests_failed")})
                            if any(native_counts.get(key) != result["server_counts"][source] for key, source in (("submitted", "measured"), ("succeeded", "succeeded"), ("failed", "failed"))):
                                result.update(status="failed", reason="native report request counts differ from controlled server")
                    if result["status"] == "completed" and tool == "ours":
                        with (output / "fact-validation.log").open("w") as log:
                            verified = subprocess.run([sys.executable, str(REPO / "benchmarks/cross_tool_runners/verify_ours.py"), str(output)], cwd=REPO, stdout=log, stderr=subprocess.STDOUT, timeout=30)
                        if verified.returncode:
                            result.update(status="failed", reason="independent formal-fact verification failed")
                    print(f"END {run_id} {result['status']} {result['server_counts']}", flush=True)
                (output / "run-manifest.json").write_text(json.dumps(result, indent=2) + "\n")
                all_results.append(result)
    (args.output / f"batch-{int(time.time())}.json").write_text(json.dumps(all_results, indent=2) + "\n")
    if any(r["status"] == "failed" for r in all_results):
        sys.exit(1)


if __name__ == "__main__":
    main()
