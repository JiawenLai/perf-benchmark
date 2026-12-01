"""Fixed, serial seven-client matrix against one already deployed inference engine.

Preparation uses the production corpus generator and an unchanged GSM8K parquet.
The clients and native report normalizers are the existing cross-tool runners.
No request metric is recomputed here, and failed/missing reports remain missing.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "benchmarks"))
from cross_tool_compare import ROOTS, TOOLS as ORIGINAL_TOOLS  # noqa: E402 - standalone benchmark entrypoint
from cross_tool_analyze import canonical  # noqa: E402
from cross_tool_runners.normalize_clients import normalize  # noqa: E402
from cross_tool_runners.ours import prefix_cache_target_settings  # noqa: E402

TOOLS = (*ORIGINAL_TOOLS, "sglang")


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identity() -> dict:
    return {
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
        "harness_sha256": digest(Path(__file__)),
        "uv_lock_sha256": digest(REPO / "uv.lock"),
        "client_adapters_sha256": {
            name: digest(REPO / "benchmarks/cross_tool_runners" / name)
            for name in ("ours.py", "vllm.py", "guidellm_aiperf.py", "guidellm_completion.py",
                         "evalscope_aisbench.py", "normalize_clients.py")
        },
        "sglang_adapter_sha256": digest(Path(__file__).with_name("sglang_native.py")),
        "python": sys.version,
        "platform": platform.platform(),
        "dependencies": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()},
    }


async def prepare(args) -> None:
    import pyarrow.parquet as pq
    from transformers import AutoTokenizer
    from perf_benchmark.corpus.service import execute

    args.output.mkdir(parents=True, exist_ok=False)
    tokenizer = AutoTokenizer.from_pretrained(str(args.tokenizer), local_files_only=True)
    recipe = {
        "model": {"path": str(args.tokenizer.resolve()), "context_tokens": 16384,
                  "template_options": {"enable_thinking": False}},
        "mode": "random", "sessions": args.requests, "seed": 42,
        "output_policy": "natural",
        "lengths": [{"turns": [{"input_tokens": args.input_tokens, "output_tokens": args.output_tokens}]}],
    }
    recipe_path = args.output / "recipe.yaml"
    write(recipe_path, recipe)
    generated = await execute("generate", recipe_path, args.output / "random-corpus")
    rows = pq.read_table(args.output / "random-corpus/data.parquet").to_pylist()
    prompts = []
    for row in rows:
        messages = json.loads(row["messages"])
        if len(messages) != 1 or messages[0]["role"] != "user":
            raise ValueError("shared random comparison requires exactly one user message")
        prompts.append(messages[0]["content"])
    gsm8k = pq.read_table(args.gsm8k, columns=["question"]).slice(0, args.requests).to_pylist()
    workloads = {"random": prompts, "gsm8k": [row["question"] for row in gsm8k]}
    manifest = {
        "identity": identity(), "requests_per_case": args.requests,
        "max_output_tokens": args.output_tokens, "random_input_target_with_template": args.input_tokens,
        "random_generation": generated,
        "gsm8k": {"source": str(args.gsm8k.resolve()), "sha256": digest(args.gsm8k),
                  "selection": f"first {args.requests} questions, original text, no answers or truncation",
                  "upstream": "https://huggingface.co/datasets/openai/gsm8k"},
        "tokenizer": {"path": str(args.tokenizer.resolve()),
                      "files": {p.name: digest(p) for p in sorted(args.tokenizer.iterdir()) if p.is_file()}},
        "workloads": {},
    }
    for name, texts in workloads.items():
        if len(texts) != args.requests or any(not isinstance(t, str) or not t for t in texts):
            raise ValueError(f"{name} must contain exactly {args.requests} nonempty prompts")
        path = args.output / f"{name}.json"
        write(path, texts)
        manifest["workloads"][name] = {
            "path": str(path.resolve()), "sha256": digest(path),
            "content_tokens": [len(tokenizer.encode(t, add_special_tokens=False)) for t in texts],
        }
    write(args.output / "manifest.json", manifest)
    print(json.dumps({"prepared": str(args.output), "requests_per_case": args.requests}))


def command(tool: str, args, directory: Path, prompts: Path) -> list[str]:
    common = ["--base-url", args.base_url, "--model", args.model,
              "--tokenizer", str(args.tokenizer.resolve()), "--prompts-file", str(prompts),
              "--completion-tokens", str(args.output_tokens), "--concurrency", str(args.current_concurrency),
              "--disable-thinking"]
    if args.reasoning_effort is not None:
        common += ["--reasoning-effort", args.reasoning_effort]
    if tool == "sglang":
        if args.reasoning_effort is not None:
            raise ValueError("this SGLang comparison uses explicit thinking=false, without reasoning_effort")
        return [str(args.env_root / "sglang-env/bin/python"),
                str(Path(__file__).with_name("sglang_native.py")), *common,
                "--output-dir", str(directory), "--requests", str(args.requests)]
    if tool in {"evalscope", "aisbench"}:
        return [str(args.env_root / f"{tool}-env/bin/python"),
                str(REPO / "benchmarks/cross_tool_runners/evalscope_aisbench.py"),
                "--tool", tool, "--root", str(ROOTS[tool]), *common,
                "--output", str(directory), "--count", str(args.requests), "--stream",
                "--timeout", str(args.timeout)]
    if tool in {"guidellm", "aiperf"}:
        return [str(args.env_root / f"{tool}-env/bin/python"),
                str(REPO / "benchmarks/cross_tool_runners/guidellm_aiperf.py"),
                "--tool", tool, *common, "--env-root", str(args.env_root.resolve()),
                "--output-dir", str(directory), "--requests", str(args.requests), "--stream",
                "--timeout", str(args.timeout)]
    if tool == "vllm":
        return [str(args.env_root / "guidellm-env/bin/python"),
                str(REPO / "benchmarks/cross_tool_runners/vllm.py"),
                "--source-root", str(ROOTS[tool]), *common,
                "--output-dir", str(directory), "--requests", str(args.requests)]
    options = []
    if args.aisbench_reference:
        options.append("--aisbench-reference")
    if args.prefix_cache_metrics_url is not None:
        options.extend(["--prefix-cache-metrics-url", args.prefix_cache_metrics_url])
    return [str(REPO / ".venv/bin/python"), str(REPO / "benchmarks/cross_tool_runners/ours.py"),
            *common, *options, "--output-dir", str(directory), "--requests", str(args.requests), "--stream",
            "--timeout", str(args.timeout)]


def environment(base_url: str) -> dict:
    result = dict(os.environ)
    result.pop("OPENAI_API_KEY", None)
    host = urllib.parse.urlsplit(base_url).hostname
    for key in ("NO_PROXY", "no_proxy"):
        result[key] = ",".join(filter(None, (result.get(key), host, "127.0.0.1", "localhost")))
    result.update(HF_HUB_OFFLINE="1", HF_DATASETS_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                  TOKENIZERS_PARALLELISM="false", NO_COLOR="1", PYTHONDONTWRITEBYTECODE="1")
    return result


def _perf_benchmark_options(args) -> dict:
    return {
        "perf_benchmark_aisbench_reference": args.aisbench_reference,
        "perf_benchmark_prefix_cache_metrics_url": args.prefix_cache_metrics_url,
    }


def preflight(args) -> dict:
    manifest = json.loads((args.inputs / "manifest.json").read_text())
    if manifest["requests_per_case"] != args.requests or manifest["max_output_tokens"] != args.output_tokens:
        raise ValueError("fixed matrix differs from prepared workload manifest")
    for data in manifest["workloads"].values():
        if digest(Path(data["path"])) != data["sha256"]:
            raise ValueError("workload changed after preparation")
    for name, expected in manifest["tokenizer"]["files"].items():
        if digest(args.tokenizer / name) != expected:
            raise ValueError("tokenizer changed after preparation")
    models_url = args.base_url.rstrip("/") + "/models"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(models_url, timeout=10) as response:
        models = json.load(response)
    if args.model not in [row["id"] for row in models["data"]]:
        raise ValueError("requested served model absent from /v1/models")
    expected = {"ours": REPO / ".venv/bin/python", "vllm": args.env_root / "guidellm-env/bin/python"}
    expected.update({tool: args.env_root / f"{tool}-env/bin/python" for tool in TOOLS if tool not in expected})
    missing = [str(expected[tool]) for tool in args.tools if not expected[tool].is_file()]
    if missing:
        raise FileNotFoundError("missing client environments: " + ", ".join(missing))
    return {"models": models, "models_url": models_url, "http_proxy_bypassed": True,
            "workload_manifest_sha256": digest(args.inputs / "manifest.json"), **_perf_benchmark_options(args)}


def _integrity_gap(name: str, integrity: object, counts: dict) -> str | None:
    status = integrity.get("status") if isinstance(integrity, dict) else None
    if name == "input_tokens" and status == "dual_sourced" and isinstance(integrity, dict):
        official = integrity.get("native_formal_total")
        usage = integrity.get("native_request_server_usage_total")
        template = integrity.get("exact_closed_thinking_template_total")
        distinct = type(official) is int and type(usage) is int and official != usage
        template_kept = type(template) is int
        if distinct and template_kept and counts.get("input_tokens") == official:
            return None
        return f"native metric integrity {name}: dual_sourced must keep the official field, server usage, and closed-thinking template as separate totals"
    if status != "matched":
        return f"native metric integrity {name}: {status}; formal values retained"
    return None


def assess_measurement(tool: str, directory: Path, view: dict, expected: int) -> dict:
    data = canonical(view)
    counts = data["counts"]
    failures, missing = [], []
    for name in ("submitted", "succeeded", "failed"):
        value = counts.get(name)
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            missing.append(f"native count {name} unavailable")
        elif value != (0 if name == "failed" else expected):
            failures.append(f"native {name}={value}; expected {0 if name == 'failed' else expected}")
    for name in ("incomplete", "cancelled"):
        if name in counts:
            value = counts[name]
            if value is None:
                missing.append(f"native count {name} unavailable")
            elif value != 0:
                failures.append(f"native {name}={value}")
    for name in ("input_tokens", "output_tokens"):
        value = counts.get(name)
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            missing.append(f"native count {name} unavailable")
        elif value == 0:
            missing.append(f"native {name}=0; no token population for comparison")
        elif value < 0:
            failures.append(f"native {name}={value}")
    for name in ("ttft_ms", "e2e_ms", "tpot_ms", "request_throughput", "output_token_throughput"):
        metric = data["metrics"].get(name, {})
        value = metric.get("value")
        if metric.get("availability") == "unavailable" or not isinstance(value, (int, float)) or not math.isfinite(value):
            missing.append(f"native metric {name} unavailable")
    for name, integrity in view.get("metric_integrity", {}).items():
        gap = _integrity_gap(name, integrity, counts)
        if gap:
            missing.append(gap)
    paths = []
    if tool == "ours":
        paths.append(directory / "results.sqlite")
    elif "raw" in view and view["raw"].get("native_report"):
        paths.append(Path(view["raw"]["native_report"]))
    else:
        paths.extend(Path(path) for path in view.get("native_sources", [])
                     if Path(path).name != "native_request_facts.json")
    sources = [{"path": str(path.resolve()), "sha256": digest(path), "bytes": path.stat().st_size}
               for path in paths if path.is_file()]
    if not sources:
        missing.append("native formal result source unavailable")
    if tool == "guidellm":
        # Exit 0, HTTP 200 stream starts, and a short native export are separate facts.
        from cross_tool_runners.guidellm_completion import measurement_gaps
        gap_failures, gap_missing = measurement_gaps(view, directory, expected)
        failures.extend(gap_failures)
        missing.extend(gap_missing)
    return {"measurement_status": "failed" if failures else "indeterminate" if missing else "passed",
            "measurement_reasons": failures + missing, "native_result_sources": sources,
            "count_coverage": {"required": ["submitted", "succeeded", "failed", "input_tokens", "output_tokens"],
                               "additional_native_counts": [name for name in ("incomplete", "cancelled") if name in counts],
                               "not_exported": [name for name in ("incomplete", "cancelled") if name not in counts],
                               "note": "No missing count filled; full success requires submitted=succeeded=expected and failed=0; additional native terminal counts must be zero when exported."}}


def retained_sources(tool: str, directory: Path) -> list[dict]:
    patterns = {
        "ours": ["results.sqlite"], "vllm": ["result.json"], "guidellm": ["benchmarks.json"],
        "aiperf": ["artifacts/profile_export_aiperf.json"], "sglang": ["native-result.jsonl", "request_outputs.json"],
        "evalscope": ["native_result.json", "native/**/benchmark_data.db"],
        "aisbench": ["native/**/performances/mock-chat/fixed-prompt.json", "native/**/performances/mock-chat/fixed-prompt.csv"],
    }
    paths = sorted({path for pattern in patterns[tool] for path in directory.glob(pattern) if path.is_file()})
    return [{"path": str(path.resolve()), "sha256": digest(path), "bytes": path.stat().st_size} for path in paths]


def run(args) -> None:
    args.inputs = args.inputs.resolve()
    args.env_root = args.env_root.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    conditions = {
        "engine": args.engine, "base_url": args.base_url, "model": args.model,
        "requests": args.requests, "max_output_tokens": args.output_tokens,
        "concurrencies": args.concurrencies, "repetitions": args.repetitions, "tools": args.tools,
        "planned_case_count": len(args.tools) * len(args.workloads) * len(args.concurrencies) * args.repetitions,
        "planned_measured_requests": len(args.tools) * len(args.workloads) * len(args.concurrencies) * args.repetitions * args.requests,
        "scope_fixed_before_first_case": "7 tools, including official SGLang bench; expanded from prior six-tool study before any formal load",
        "workloads": args.workloads, "stream": True, "temperature": 0,
        "output_policy": "natural; max token cap only, EOS is respected",
        "reasoning_effort": args.reasoning_effort,
        "chat_template_kwargs": {"enable_thinking": False},
        "cache_policy": args.cache_policy,
        **_perf_benchmark_options(args),
        "ordering": "serial cases; reverse tool order on the second repetition",
        "observation": "disabled for perf-benchmark; validate monitoring in separate runs",
        "vllm_bench_probe": "official benchmark may issue one readiness probe before its measured requests",
        "network": "direct endpoint; NO_PROXY includes target host; urllib proxy handler disabled",
        "authentication": "unauthenticated private test service; inherited OPENAI_API_KEY omitted from client environments",
    }
    report = {"status": "preflighting", "identity": identity(), "conditions": conditions, "runs": []}
    write(args.output / "report.json", report)
    try:
        report["preflight"] = preflight(args)
    except Exception as exc:
        report.update(status="failed_preflight", error=f"{type(exc).__name__}: {exc}")
        write(args.output / "report.json", report)
        raise
    env = environment(args.base_url)
    report["status"] = "running"
    for repetition in range(1, args.repetitions + 1):
        ordered = args.tools if repetition % 2 else list(reversed(args.tools))
        for workload in args.workloads:
            for concurrency in args.concurrencies:
                args.current_concurrency = concurrency
                for tool in ordered:
                    case_id = f"r{repetition:02}-{workload}-c{concurrency}-{tool}"
                    directory = args.output / case_id
                    directory.mkdir()
                    cmd = command(tool, args, directory, args.inputs / f"{workload}.json")
                    case = {"id": case_id, "tool": tool, "workload": workload,
                            "concurrency": concurrency, "repetition": repetition,
                            "directory": str(directory), "argv": cmd, "process_status": "running",
                            "measurement_status": "pending"}
                    report["runs"].append(case)
                    write(args.output / "report.json", report)
                    started = time.monotonic()
                    print(f"START {args.engine} {case_id}", flush=True)
                    try:
                        with (directory / "stdout.log").open("w") as stdout, (directory / "stderr.log").open("w") as stderr:
                            process = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=stdout, stderr=stderr,
                                                       start_new_session=True)
                            try:
                                returncode = process.wait(timeout=args.timeout + 60)
                            except BaseException:
                                os.killpg(process.pid, signal.SIGTERM)
                                try:
                                    process.wait(timeout=10)
                                except subprocess.TimeoutExpired:
                                    os.killpg(process.pid, signal.SIGKILL)
                                    process.wait()
                                raise
                        case["returncode"] = returncode
                        case["process_status"] = "completed" if returncode == 0 else "failed"
                        case["measurement_status"] = "indeterminate"
                        if returncode == 0 and tool in {"guidellm", "aiperf", "vllm"}:
                            write(directory / "normalized.json", normalize(tool, directory))
                        native_path = directory / "normalized.json"
                        if native_path.exists():
                            case["normalized_view"] = json.loads(native_path.read_text())
                            case["normalized_sha256"] = digest(native_path)
                            case.update(assess_measurement(tool, directory, case["normalized_view"], args.requests))
                        elif returncode == 0:
                            raise RuntimeError("client exited successfully without a native formal report")
                    except subprocess.TimeoutExpired as exc:
                        case.update(process_status="failed_timeout", measurement_status="indeterminate",
                                    error=str(exc), wall_seconds=time.monotonic() - started)
                        report["status"] = "aborted_after_timeout"
                        write(args.output / "report.json", report)
                        raise
                    except Exception as exc:
                        if case["process_status"] == "running":
                            case["process_status"] = "failed_to_launch"
                        case.update(measurement_status="indeterminate", error=f"{type(exc).__name__}: {exc}")
                    if not case.get("native_result_sources"):
                        case["native_result_sources"] = retained_sources(tool, directory)
                    case["wall_seconds"] = time.monotonic() - started
                    write(args.output / "report.json", report)
                    print(f"END {case_id} process={case['process_status']} measurement={case['measurement_status']} {case['wall_seconds']:.2f}s", flush=True)
    report["status"] = ("completed_with_failures" if any(c["process_status"] != "completed" or c["measurement_status"] == "failed" for c in report["runs"])
                        else "indeterminate" if any(c["measurement_status"] != "passed" for c in report["runs"])
                        else "completed")
    report["final_identity"] = identity()
    if any(report["identity"][key] != report["final_identity"][key]
           for key in ("git_commit", "harness_sha256", "uv_lock_sha256", "client_adapters_sha256", "sglang_adapter_sha256")):
        report["status"] = "indeterminate_source_changed"
    write(args.output / "report.json", report)


def _metrics_url(value: str) -> str:
    try:
        prefix_cache_target_settings(value)
    except ValueError:
        raise argparse.ArgumentTypeError("expected an absolute HTTP(S) URL without credentials, query or fragment") from None
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--tokenizer", type=Path, required=True)
    prep.add_argument("--gsm8k", type=Path, default=REPO / "repository/datasets/gsm8k/test-00000-of-00001.parquet")
    prep.add_argument("--output", type=Path, required=True)
    prep.add_argument("--requests", type=int, default=16)
    prep.add_argument("--input-tokens", type=int, default=512)
    prep.add_argument("--output-tokens", type=int, default=128)
    for action in ("preflight", "run"):
        entry = sub.add_parser(action)
        entry.add_argument("--engine", choices=("sglang", "vllm"), required=True)
        entry.add_argument("--base-url", required=True)
        entry.add_argument("--aisbench-reference", action="store_true",
                           help="Compute AISBench reference metrics in perf-benchmark cases")
        entry.add_argument("--prefix-cache-metrics-url", type=_metrics_url,
                           help="Prometheus URL for prefix-cache counters in perf-benchmark cases")
        entry.add_argument("--model", required=True)
        entry.add_argument("--tokenizer", type=Path, required=True)
        entry.add_argument("--inputs", type=Path, required=True)
        entry.add_argument("--env-root", type=Path, default=REPO / ".scratch/real-serving-2026-10-28/env")
        entry.add_argument("--output", type=Path, required=True)
        entry.add_argument("--requests", type=int, default=16)
        entry.add_argument("--output-tokens", type=int, default=128)
        entry.add_argument("--concurrencies", nargs="+", type=int, default=[1, 4])
        entry.add_argument("--repetitions", type=int, default=2)
        entry.add_argument("--tools", nargs="+", choices=TOOLS, default=list(TOOLS))
        entry.add_argument("--workloads", nargs="+", choices=("random", "gsm8k"), default=["random", "gsm8k"])
        entry.add_argument("--reasoning-effort")
        entry.add_argument("--cache-policy", required=True, help="Observed engine cache state/configuration, retained verbatim")
        entry.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    if args.action == "prepare":
        asyncio.run(prepare(args))
    elif args.action == "preflight":
        args.output.mkdir(parents=True, exist_ok=False)
        write(args.output / "preflight.json", preflight(args))
    else:
        run(args)


if __name__ == "__main__":
    main()
