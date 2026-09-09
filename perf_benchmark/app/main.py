from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml
import uvloop

from perf_benchmark import __version__
from perf_benchmark.app.config import load_config
from perf_benchmark.core.errors import PipelineError
from perf_benchmark.pipeline.coordinator import Coordinator


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="perf-benchmark")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("config", type=Path)
    report = commands.add_parser("report")
    report.add_argument("database", type=Path)
    report.add_argument("--output", type=Path, required=True)
    report.add_argument("--grafana-url", default="")
    observe = commands.add_parser("observe")
    observe.add_argument("database", type=Path)
    observe.add_argument("--config", type=Path)
    results = commands.add_parser("results")
    result_commands = results.add_subparsers(dest="results_command", required=True)
    serve = result_commands.add_parser("serve")
    serve.add_argument("--root", type=Path, required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8088)
    serve.add_argument("--prometheus-url", default="http://127.0.0.1:9090")
    serve.add_argument("--loki-url", default="http://127.0.0.1:3100")
    serve.add_argument("--tempo-url", default="http://127.0.0.1:3200")
    dataset = commands.add_parser("dataset")
    operations = dataset.add_subparsers(dest="dataset_command", required=True)
    for name in ("stats", "generate", "compare"):
        operation = operations.add_parser(name)
        operation.add_argument("config", type=Path)
        if name != "compare":
            operation.add_argument("--output", type=Path, required=True)
    return root


async def run_config(path: Path) -> int:
    config, base_dir = load_config(path)
    run = await Coordinator().execute(config, base_dir=base_dir)
    print(json.dumps({
        "run_id": run.id,
        "status": run.status,
        "metrics": run.metrics,
        "artifacts": run.artifacts,
    }, ensure_ascii=False))
    return 0 if run.status == "succeeded" else 1


def console_main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "run":
            return uvloop.run(run_config(args.config))
        if args.command == "report":
            from perf_benchmark.app.report import generate

            result = uvloop.run(generate(args.database, args.output, args.grafana_url))
            print(result.outputs[0].location)
            return 0
        if args.command == "observe":
            from perf_benchmark.app.observe import main

            return main([str(args.database), *(["--config", str(args.config)] if args.config else [])])
        if args.command == "results":
            from perf_benchmark.app.results import serve

            serve(args.root, args.host, args.port, prometheus_url=args.prometheus_url, loki_url=args.loki_url, tempo_url=args.tempo_url)
            return 0
        if args.command == "dataset":
            from perf_benchmark.corpus.service import execute

            result = uvloop.run(execute(args.dataset_command, args.config, getattr(args, "output", None)))
            print(yaml.safe_dump(result, allow_unicode=True, sort_keys=True))
            return 0
    except (OSError, TypeError, ValueError, PipelineError, yaml.YAMLError) as exc:
        print(f"perf-benchmark: {exc}", file=sys.stderr)
        return 2
    return 2
