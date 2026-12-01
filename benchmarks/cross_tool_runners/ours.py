"""Run the production perf-benchmark CLI and export its formal ResultReader data.

The fixture, command, native SQLite and native metric units are retained. The
normalized export changes units and names only; it does not replace metric
formulas, unavailable values, sample cohorts or measurement windows.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROMPT = " ".join(["A"] * 32)
METRIC_NAMES = {
    "ttft_ms": "ttft",
    "tpot_ms": "tpot",
    "itl_ms": "itl",
    "e2e_ms": "e2e",
    "time_to_last_output_ms": "time_to_last_output",
    "response_drain_ms": "response_drain",
    "request_throughput": "workload_rps",
    "input_token_throughput": "workload_prompt",
    "output_token_throughput": "workload_completion",
    "total_token_throughput": "workload_total",
    "benchmark_duration": "window_duration",
}
COUNT_NAMES = {
    "submitted": "admitted",
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "attempts": "attempts",
    "input_tokens": "total_prompt_tokens",
    "output_tokens": "total_completion_tokens",
}


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _json_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(_json_value(value), indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def prefix_cache_target_settings(url: str) -> dict:
    from perf_benchmark.integrations.prefix_cache_observation import PrefixCacheSettings

    settings = {"targets": [{"name": "backend", "url": url}]}
    PrefixCacheSettings.parse(settings)
    return settings


def prepare_ours(
    output_dir: Path,
    base_url: str,
    tokenizer: Path,
    *,
    request_count: int = 40,
    concurrency: int = 1,
    stream: bool = True,
    completion_tokens: int = 8,
    model: str = "mock-model",
    prompt: str = DEFAULT_PROMPT,
    prompts: Sequence[str] | None = None,
    reasoning_effort: str | None = None,
    disable_thinking: bool = False,
    aisbench_reference: bool = False,
    prefix_cache_metrics_url: str | None = None,
) -> list[str]:
    """Write a native Run YAML for the shared fixed request fixture."""
    if min(request_count, concurrency, completion_tokens) < 1:
        raise ValueError("requests, concurrency and completion tokens must be positive")
    if not model or (prompts is None and not prompt):
        raise ValueError("model and prompt must be non-empty")
    if prompts is None:
        request_prompts = (prompt,) * request_count
    else:
        if isinstance(prompts, str) or len(prompts) != request_count or any(
            not isinstance(value, str) or not value for value in prompts
        ):
            raise ValueError("prompts must contain exactly requests non-empty strings")
        request_prompts = tuple(prompts)
    if reasoning_effort is not None and not reasoning_effort:
        raise ValueError("reasoning effort must be non-empty when provided")
    prefix_cache = None if prefix_cache_metrics_url is None else prefix_cache_target_settings(prefix_cache_metrics_url)
    output_dir = output_dir.resolve()
    tokenizer = tokenizer.resolve(strict=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    fixture = output_dir / "fixture.jsonl"
    fixture.write_text(
        "".join(json.dumps({
            "id": f"mock-{index:06d}",
            "token_name": f"mock-{index:06d}",
            "created": "2026-10-13T00:00:00+00:00",
            "messages": [{"role": "user", "content": request_prompt}],
        }, ensure_ascii=False) + "\n" for index, request_prompt in enumerate(request_prompts)),
        encoding="utf-8",
    )
    config = {
        "name": f"cross-tool-ours-c{concurrency}-{'stream' if stream else 'nonstream'}",
        "seed": 42,
        "logging": {"level": "WARNING", "stream": "stderr"},
        "observation": {"enabled": False, "trace_mode": "benchmark"},
        "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "data_files": str(fixture), "split": "train",
                "batch_rows": 128,
            }},
            "normalization": {"plugin": "openai-messages", "settings": {
                "tokenizer_path": str(tokenizer), "multi_turn": False,
            }},
            "selector": {"plugin": "all", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": base_url.rstrip("/").removesuffix("/v1"),
                "endpoint": "/v1/chat/completions", "model": model,
                "stream": stream, "timeout_seconds": 300,
                "connection_scope": "trial", "cache_isolation": "none",
                "max_tokens": completion_tokens,
            }},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": concurrency,
            }},
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {
                "path": str(output_dir / "results.sqlite"),
            }},
            "exporter": {},
        },
    }
    if aisbench_reference:
        config["pipeline"]["metrics"]["settings"]["aisbench"] = True
        config["pipeline"]["executor"]["settings"]["aisbench_tokenizer_path"] = str(tokenizer)
    if prefix_cache is not None:
        config["application"] = {"prefix_cache": prefix_cache}
    parameters = {"temperature": 0}
    if reasoning_effort is not None:
        parameters["reasoning_effort"] = reasoning_effort
    if disable_thinking:
        parameters["chat_template_kwargs"] = {"enable_thinking": False}
    config["hooks"] = {"events": {"trial.before_start": [
        {"hook": "request-parameters", "settings": {"parameters": parameters}},
    ]}}
    # JSON is a YAML subset supported by the production config loader. This
    # avoids introducing a second YAML library solely for the benchmark runner.
    config_path = output_dir / "Run.yaml"
    _write_json(config_path, config)
    return ["uv", "run", "perf-benchmark", "run", str(config_path)]


def _normalized_metric(native_name: str, record: Mapping[str, Any], *, milliseconds: bool) -> dict[str, Any]:
    statistic = "value" if "value" in record["statistics"] else "am"
    # Aggregated records include count statistics even when their mean is not
    # observable. Use the selected point's availability, rather than the family's
    # availability (which may be available solely because its count is known).
    metadata = record["statistic_metadata"][statistic] if "statistic_metadata" in record else record
    unit = metadata["unit"]
    multiplier = 1000.0 if milliseconds and unit == "s" else 1.0
    if milliseconds and unit not in {"s", "ms"}:
        raise ValueError(f"unexpected time unit for {native_name}: {unit}")
    statistics = {
        name: value * multiplier if value is not None and name not in {"n", "eligible_n"} else value
        for name, value in record["statistics"].items()
    }
    return {
        "value": statistics.get(statistic),
        "unit": "ms" if milliseconds else unit,
        "native_name": native_name,
        "native_unit": unit,
        "availability": metadata["availability"],
        "unavailable_reason": metadata["unavailable_reason"],
        "primary_statistic": statistic,
        "stats": statistics,
    }


def extract_results(output_dir: Path, *, request_count: int) -> dict[str, Any]:
    """Read the actual SQLite through ResultReader; preserve all formal facts."""
    from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

    reader = SQLiteResultReader(output_dir / "results.sqlite")
    run_ids = reader.run_ids()
    if len(run_ids) != 1:
        raise ValueError("cross-tool case must contain exactly one Run")
    run_id = run_ids[0]
    trials = reader.trials(run_id)
    if len(trials) != 1:
        raise ValueError("cross-tool case must contain exactly one Trial")
    trial_id = trials[0]["trial_id"]
    metrics = reader.metric_points(run_id, scope="trial", scope_id=trial_id, window="overall")
    windows = reader.metric_windows(run_id, scope="trial", scope_id=trial_id)
    turns = tuple(reader.iter_turn_records(run_id))
    attempts = tuple(reader.iter_attempt_records(run_id))
    native = {
        "reader": "SQLiteResultReader",
        "location": reader.location,
        "run_id": run_id,
        "run": reader.run_record(run_id),
        "summary": reader.summary(run_id),
        "trials": trials,
        "windows": windows,
        "overall_metrics": metrics,
        "turns": turns,
        "attempts": attempts,
    }
    _write_json(output_dir / "raw-resultreader.json", native)
    normalized_metrics = {
        name: _normalized_metric(native_name, metrics[native_name], milliseconds=name.endswith("_ms"))
        for name, native_name in METRIC_NAMES.items()
    }
    counts = {name: metrics[native_name]["statistics"]["value"] for name, native_name in COUNT_NAMES.items()}
    counts["requested"] = request_count
    per_request = []
    for turn in turns:
        request_metrics = turn["metrics"]
        per_request.append({
            "turn_id": turn["turn_id"],
            "ordinal": turn["ordinal"],
            "status": turn["status"],
            "usage": turn["usage"],
            "request": turn["measurements"].get("request"),
            "metrics": {
                name: _normalized_metric(native_name, request_metrics[native_name], milliseconds=True)
                for name, native_name in METRIC_NAMES.items()
                if name.endswith("_ms") and native_name in request_metrics
            },
        })
    _write_json(output_dir / "per-request.json", per_request)
    normalized = {
        "tool": "perf-benchmark", "run_id": run_id, "trial_id": trial_id,
        "window": "overall", "counts": counts, "metrics": normalized_metrics,
        "windows": windows,
        "raw_distributions": {
            name: [row["metrics"][name]["value"] for row in per_request
                   if row["status"] == "succeeded" and name in row["metrics"]
                   and row["metrics"][name]["availability"] == "available"]
            for name in ("ttft_ms", "tpot_ms", "e2e_ms", "time_to_last_output_ms", "response_drain_ms")
        },
        "itl_raw_samples": {
            "availability": "unavailable",
            "reason": "output event samples are released after batch metric derivation; native formal aggregate is retained",
        },
        "statistics_contract": {"standard_deviation": "sample", "quantile": "discrete"},
        "native_export": "raw-resultreader.json", "per_request_export": "per-request.json",
    }
    _write_json(output_dir / "normalized.json", normalized)
    return normalized


def run_cli(command: list[str], output_dir: Path, *, request_count: int, timeout: float = 240) -> int:
    environment = os.environ | {
        "HF_HUB_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false", "NO_COLOR": "1",
    }
    version_command = ["uv", "run", "python", "-c",
        "import importlib.metadata,json; print(json.dumps({d.metadata['Name']:d.version for d in importlib.metadata.distributions()},sort_keys=True))"]
    dependencies = json.loads(subprocess.check_output(version_command, cwd=REPO_ROOT, env=environment, text=True))
    _write_json(output_dir / "command.json", {
        "argv": command, "cwd": str(REPO_ROOT),
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip(),
        "source_files": {
            path: hashlib.sha256((REPO_ROOT / path).read_bytes()).hexdigest()
            for path in (
                "perf_benchmark/plugins/metrics/standard/formulas.py",
                "perf_benchmark/plugins/metrics/standard/catalog.py",
                "perf_benchmark/plugins/metrics/standard/window_calculations.py",
                "perf_benchmark/plugins/metrics/standard/distribution_calculations.py",
                "benchmarks/cross_tool_runners/ours.py",
            )
        },
        "environment": {key: environment[key] for key in (
            "HF_HUB_OFFLINE", "HF_DATASETS_OFFLINE", "TOKENIZERS_PARALLELISM", "NO_COLOR",
        )},
        "dependencies": dependencies, "warmup_requests": 0, "retries": 0,
        "observation_enabled": False, "trace_mode": "benchmark",
        "fixture_sha256": hashlib.sha256((output_dir / "fixture.jsonl").read_bytes()).hexdigest(),
        "config": "Run.yaml", "result_location": "results.sqlite",
        "measurement_entrypoint": "official production CLI: uv run perf-benchmark run",
    })
    started = time.monotonic()
    result: dict[str, Any] = {}
    try:
        with (output_dir / "launch.log").open("w", encoding="utf-8") as log:
            completed = subprocess.run(command, cwd=REPO_ROOT, env=environment, stdout=log,
                                       stderr=subprocess.STDOUT, timeout=timeout, check=False)
        result["exit_code"] = completed.returncode
    except subprocess.TimeoutExpired:
        result.update(exit_code=124, error="production CLI timeout")
    finally:
        result["wall_seconds"] = time.monotonic() - started
        _write_json(output_dir / "launch-result.json", result)
    if (output_dir / "results.sqlite").exists():
        extract_results(output_dir, request_count=request_count)
    return result["exit_code"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--completion-tokens", type=int, default=8)
    parser.add_argument("--model", default="mock-model")
    prompt_group = parser.add_mutually_exclusive_group()
    prompt_group.add_argument("--prompt", default=DEFAULT_PROMPT)
    prompt_group.add_argument("--prompts-file", type=Path,
                              help="JSON array containing exactly requests prompt strings")
    parser.add_argument("--reasoning-effort", help="Explicit service reasoning effort")
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--aisbench-reference", action="store_true",
                        help="Publish AISBench total and stable metrics using the workload tokenizer")
    parser.add_argument("--prefix-cache-metrics-url",
                        help="Engine Prometheus URL for prefix-cache measurements")
    parser.add_argument("--stream", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--timeout", type=float, default=240)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    if (output / "results.sqlite").exists():
        raise FileExistsError("use a new output directory for every measured run")
    prompts = None
    if args.prompts_file is not None:
        prompts = json.loads(args.prompts_file.read_text(encoding="utf-8"))
        if not isinstance(prompts, list):
            raise ValueError("prompts file must contain a JSON array")
    command = prepare_ours(output, args.base_url, args.tokenizer, request_count=args.requests,
                           concurrency=args.concurrency, stream=args.stream,
                           completion_tokens=args.completion_tokens, model=args.model,
                           prompt=args.prompt, prompts=prompts,
                           reasoning_effort=args.reasoning_effort, disable_thinking=args.disable_thinking,
                           aisbench_reference=args.aisbench_reference,
                           prefix_cache_metrics_url=args.prefix_cache_metrics_url)
    if args.prepare_only:
        print(json.dumps(command))
        return
    raise SystemExit(run_cli(command, output, request_count=args.requests, timeout=args.timeout))


if __name__ == "__main__":
    main()
