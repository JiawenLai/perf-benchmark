"""Run one independently generated and warmed prefix-cache workload per concurrency."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

import yaml

from perf_benchmark.app.workbench_form_fields import DEFAULT_SCENARIO_SEED
from perf_benchmark.corpus.synthetic import tokenid_prefix_plan


def configs(args, concurrency, seed):
    count = 4 * concurrency
    recipe = {
        "mode": "tokenid",
        "tokenize_prompt": True,
        "model": {"path": str(args.tokenizer.resolve()), "context_tokens": args.context_tokens},
        "sessions": count,
        "input": args.input_tokens,
        "output_tokens": args.output_tokens,
        "shared_prefix_ratio": 0.9,
        "prefix_groups": concurrency,
        "seed": seed,
        "output_policy": "fixed",
    }
    prefix = tokenid_prefix_plan(recipe)["shared_prefix_tokens"]
    if prefix == 0:
        raise ValueError("The input must contain at least one shared prefix token")
    executor = {
        "base_url": args.base_url,
        "model": args.model,
        "stream": True,
        "cache_isolation": "salt",
        "timeout_seconds": 600,
    }
    if os.environ.get("PERF_BENCHMARK_API_KEY"):
        executor["api_keys"] = [{"env": "PERF_BENCHMARK_API_KEY"}]
    run = {
        "name": f"AISBench prefix warmup C{concurrency} seed {seed}",
        "seed": seed,
        "application": {
            "conditions": {"gpu_count": args.gpu_count},
            "preparation": {
                "adapter": "vllm",
                "exclusive": True,
                "warmup_requests": 0,
                "timeout_seconds": 1800,
                "cache_warmup": {
                    "source": "token_prefix",
                    "tokens": prefix,
                    "max_requests": concurrency,
                    "repeats": 2,
                    "concurrency": 2,
                    "request_limit": 2 * concurrency,
                },
            },
        },
        "hooks": {
            "events": {
                "trial.before_start": [
                    {"hook": "request-parameters", "settings": {"parameters": {"temperature": 0}}},
                ],
            },
        },
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {
                    "dataset": "parquet",
                    "split": "train",
                    "data_files": "data/data.parquet",
                    "batch_rows": 8,
                },
            },
            "normalization": {"plugin": "tokenize-prompt"},
            "selector": {"plugin": "all"},
            "executor": {"plugin": "openai-completions", "settings": executor},
            "scheduler": {
                "plugin": "turn-closed-loop",
                "settings": {
                    "max_concurrency": concurrency,
                    "stop": {"session_count": count},
                    "on_exhausted": "error",
                },
            },
            "metrics": {"plugin": "standard"},
            "saver": {"plugin": "sqlite", "settings": {"path": "results.sqlite"}},
            "exporter": {"plugins": [{"plugin": "html", "settings": {"output": "report.html"}}]},
        },
    }
    return recipe, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("concurrency", type=int, nargs="+", help="concurrency points, in run order")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True, help="served model ID")
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument(
        "--context-tokens", type=int, required=True, help="actual serving context limit"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="new directory for configs and results"
    )
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SCENARIO_SEED, help="starting seed, incremented once per round"
    )
    parser.add_argument("--input-tokens", type=int, default=262144)
    parser.add_argument("--output-tokens", type=int, default=1024)
    parser.add_argument("--gpu-count", type=int, default=16)
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help="write YAMLs without generating data or sending requests",
    )
    args = parser.parse_args()
    if (
        min(args.input_tokens, args.gpu_count, *args.concurrency) < 1
        or not 1 <= args.output_tokens <= 2**20
    ):
        parser.error(
            "lengths, device count and concurrency must be positive; output tokens must be at most 1048576"
        )
    if args.input_tokens + args.output_tokens > args.context_tokens:
        parser.error(
            f"serving context must be at least {args.input_tokens + args.output_tokens} tokens"
        )
    try:
        points = [configs(args, c, args.seed + index) for index, c in enumerate(args.concurrency)]
    except ValueError as error:
        parser.error(str(error))
    args.output.mkdir(parents=True, exist_ok=False)
    command = [sys.executable, "-m", "perf_benchmark"]
    for index, (recipe, run) in enumerate(points, 1):
        concurrency = recipe["prefix_groups"]
        point = args.output / f"round-{index:02d}-c{concurrency}"
        point.mkdir()
        for name, config in (("generate.yaml", recipe), ("run.yaml", run)):
            (point / name).write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        print(
            f"{point}: C={concurrency}, seed={recipe['seed']}, warmup={2 * concurrency}, formal={recipe['sessions']}",
            flush=True,
        )
        if not args.plan_only:
            subprocess.run(
                command
                + [
                    "dataset",
                    "generate",
                    str(point / "generate.yaml"),
                    "--output",
                    str(point / "data"),
                ],
                check=True,
            )
            subprocess.run(command + ["run", str(point / "run.yaml")], check=True)


if __name__ == "__main__":
    main()
