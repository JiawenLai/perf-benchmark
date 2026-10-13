"""Sequential real-client experiments on the user's existing Ollama service."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from cross_tool_compare import REPO, ROOTS, TOOLS
from cross_tool_analyze import canonical
from cross_tool_runners.normalize_clients import normalize


def write(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def command(tool: str, args, output: Path) -> list[str]:
    common = ["--base-url", args.base_url, "--model", args.model, "--tokenizer", str(args.tokenizer), "--prompts-file", str(args.prompts_file), "--completion-tokens", "256", "--reasoning-effort", "none"]
    case_args = ["--concurrency", str(args.current_concurrency)]
    if tool in {"evalscope", "aisbench"}:
        return [str(args.env_root / f"{tool}-env/bin/python"), str(REPO / "benchmarks/cross_tool_runners/evalscope_aisbench.py"), "--tool", tool, "--root", str(ROOTS[tool]), *common, *case_args, "--output", str(output), "--count", str(args.requests), "--stream", "--timeout", str(args.timeout)]
    if tool in {"guidellm", "aiperf"}:
        return [str(args.env_root / f"{tool}-env/bin/python"), str(REPO / "benchmarks/cross_tool_runners/guidellm_aiperf.py"), "--tool", tool, *common, *case_args, "--output-dir", str(output), "--requests", str(args.requests), "--stream", "--use-legacy-max-tokens", "--timeout", str(args.timeout)]
    if tool == "vllm":
        return [str(args.env_root / "guidellm-env/bin/python"), str(REPO / "benchmarks/cross_tool_runners/vllm.py"), "--source-root", str(ROOTS[tool]), *common, *case_args, "--output-dir", str(output), "--requests", str(args.requests)]
    return [str(REPO / ".venv/bin/python"), str(REPO / "benchmarks/cross_tool_runners/ours.py"), *common, *case_args, "--output-dir", str(output), "--requests", str(args.requests), "--stream", "--timeout", str(args.timeout)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--model", default="qwen3.5:0.8b")
    parser.add_argument("--env-root", type=Path, default=Path("/tmp/perf-benchmark-cross-tools-2026-10-13"))
    parser.add_argument("--tokenizer", type=Path, default=Path("/tmp/perf-benchmark-ollama-2026-10-13/tokenizer"))
    parser.add_argument("--prompts-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=8)
    parser.add_argument("--concurrencies", type=int, nargs="+", default=[1, 2, 4, 8])
    parser.add_argument("--tools", nargs="+", choices=TOOLS, default=list(TOOLS))
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    args.prompts_file = args.prompts_file.resolve()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    prompts = json.loads(args.prompts_file.read_text())
    if len(prompts) != args.requests or not all(isinstance(prompt, str) and prompt for prompt in prompts):
        raise ValueError("one nonempty shared prompt per measured request is required")
    source_hash = hashlib.sha256(args.prompts_file.read_bytes()).hexdigest()
    results = []
    for concurrency in args.concurrencies:
        if concurrency < 1 or concurrency > args.requests:
            raise ValueError("concurrency must be positive and no larger than sample count")
        args.current_concurrency = concurrency
        order = list(args.tools)
        random.Random(20261013 + concurrency).shuffle(order)
        for tool in order:
            run_id = f"{tool}-c{concurrency}"
            output = args.output / run_id
            if output.exists() and args.resume:
                attempts = [output] + sorted(
                    args.output.glob(f"{run_id}-attempt*"),
                    key=lambda path: int(path.name.rsplit("-attempt", 1)[1]),
                )
                reusable = None
                for candidate in reversed(attempts):
                    record = candidate / "run-manifest.json"
                    if not record.is_file():
                        continue
                    previous = json.loads(record.read_text())
                    identity = previous["corpus_sha256"] == source_hash and previous["requests"] == args.requests and previous["model"] == args.model and previous["endpoint"] == args.base_url
                    if identity and previous["status"] == "completed" and previous.get("input_target_matches_native_total") and previous.get("output_target_matches_native_total"):
                        reusable = previous
                        break
                if reusable is not None:
                    results.append(reusable)
                    print(f"REUSE {reusable['id']} completed native result", flush=True)
                    continue
                attempt = 2
                while output.exists():
                    output = args.output / f"{run_id}-attempt{attempt}"
                    attempt += 1
                run_id = output.name
            output.mkdir(exist_ok=False)
            argv = command(tool, args, output)
            write(output / "harness-command.json", {"argv": argv, "cwd": str(REPO)})
            manifest = {"id": run_id, "tool": tool, "model": args.model, "endpoint": args.base_url, "concurrency": concurrency, "requests": args.requests, "target_input_tokens": 1024, "target_output_tokens": 256, "corpus_sha256": source_hash, "started_at": datetime.now(timezone.utc).isoformat(), "status": "running", "native_probe_requests": 1 if tool == "vllm" else 0}
            write(output / "run-manifest.json", manifest)
            write(args.output / "progress.json", {"current": manifest, "completed": len(results), "planned": len(args.concurrencies)*len(args.tools)})
            print(f"START {run_id} requests={args.requests}", flush=True)
            started = time.monotonic()
            with (output / "harness.log").open("w") as log:
                try:
                    completed = subprocess.run(argv, cwd=REPO, stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout)
                    manifest.update(returncode=completed.returncode, status="completed" if completed.returncode == 0 else "failed")
                except subprocess.TimeoutExpired:
                    manifest.update(status="failed", reason=f"native client process exceeded {args.timeout} seconds")
            manifest.update(wall_seconds=time.monotonic()-started, finished_at=datetime.now(timezone.utc).isoformat())
            normalized = output / "normalized.json"
            try:
                if tool in {"guidellm", "aiperf", "vllm"} and manifest["status"] == "completed":
                    write(normalized, normalize(tool, output))
                if normalized.is_file():
                    native = canonical(json.loads(normalized.read_text()))
                    manifest["counts"] = native["counts"]
                    if native["counts"]["submitted"] != args.requests or native["counts"]["succeeded"] != args.requests or native["counts"]["failed"] != 0:
                        manifest.update(status="failed", reason="native terminal request counts do not cover the full corpus successfully")
                    manifest["input_target_matches_native_total"] = native["counts"].get("input_tokens") == args.requests * 1024
                    manifest["output_target_matches_native_total"] = native["counts"].get("output_tokens") == args.requests * 256
                    if not manifest["input_target_matches_native_total"] or not manifest["output_target_matches_native_total"]:
                        manifest.update(status="failed", reason="native token usage does not match the requested 1024/256 workload")
                elif manifest["status"] == "completed":
                    manifest.update(status="failed", reason="native report missing")
                if tool == "ours" and normalized.is_file():
                    with (output / "fact-validation.log").open("w") as log:
                        check = subprocess.run([sys.executable, str(REPO / "benchmarks/cross_tool_runners/verify_ours.py"), str(output)], cwd=REPO, stdout=log, stderr=subprocess.STDOUT, timeout=60)
                    manifest["independent_facts_verified"] = check.returncode == 0
                    if check.returncode:
                        manifest.update(status="failed", reason="independent formal-fact verification failed")
            except Exception as error:
                manifest.update(status="failed", normalization_error=f"{type(error).__name__}: {error}")
            write(output / "run-manifest.json", manifest)
            results.append(manifest)
            write(args.output / "experiment-results.json", results)
            print(f"END {run_id} {manifest['status']} {manifest.get('counts')}", flush=True)
    write(args.output / "experiment-results.json", results)
    write(args.output / "progress.json", {"completed": len(results), "planned": len(results), "status": "finished"})
    if any(result["status"] != "completed" for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
