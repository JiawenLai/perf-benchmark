from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from perf_benchmark import __version__
from perf_benchmark.application import run_benchmark
from perf_benchmark.config import (
    load_effective_config,
    parse_legacy_cli,
)
from perf_benchmark.config.schema_export import export_schema
from perf_benchmark.dataset_stats import legacy_stats_inputs, prepare_and_analyze, render_html
from perf_benchmark.results.reports import ReportService
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "validate"):
        child = subparsers.add_parser(command)
        child.add_argument("--config", required=True)
        child.add_argument("--set", action="append", default=[], metavar="PATH=VALUE")
    export = subparsers.add_parser("export")
    export.add_argument("--db", required=True)
    export_ids = export.add_mutually_exclusive_group(required=True)
    export_ids.add_argument("--trial-id")
    export_ids.add_argument(
        "--run-ids",
        help="comma-separated run IDs for aligned comparison export",
    )
    export.add_argument("--format", required=True, choices=("csv", "xlsx", "html"))
    export.add_argument("--output", required=True)
    stats = subparsers.add_parser("stats")
    stats.add_argument("--config")
    stats.add_argument("--dataset-path")
    stats.add_argument("--dataset-type", "--dataset", default="openai-messages")
    stats.add_argument("--output")
    stats.add_argument("--max-samples", type=int, default=100_000)
    stats.add_argument("--no-html", action="store_true")
    schema = subparsers.add_parser("schema")
    schema.add_argument("--output")
    return parser
def main(argv: Sequence[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    if values and values[0] in {"dynamic", "multi-turn"}:
        asyncio.run(run_benchmark(parse_legacy_cli(values, base_dir=Path.cwd())))
        return 0
    if values and (values[0] == "--config" or values[0].startswith("--config=")):
        legacy = argparse.ArgumentParser(prog="perf-benchmark")
        legacy.add_argument("--config", required=True)
        config_args = legacy.parse_args(values)
        asyncio.run(run_benchmark(load_effective_config(config_args.config)))
        return 0
    args = build_parser().parse_args(values)
    if args.command == "schema":
        content = export_schema()
        if args.output is None:
            print(content)
        else:
            destination = Path(args.output)
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_suffix(f"{destination.suffix}.tmp")
            try:
                temporary.write_text(content, encoding="utf-8")
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
        return 0
    if args.command == "export":
        service = ReportService(args.db)
        if args.run_ids:
            run_ids = tuple(item.strip() for item in args.run_ids.split(",") if item.strip())
            service.export_comparison(run_ids, args.format, args.output)
        else:
            service.export(args.trial_id, args.format, args.output)
        return 0
    if args.command == "stats":
        if args.config:
            config = load_effective_config(args.config)
            dataset, workload = config.dataset, config.workload
        elif args.dataset_path:
            dataset, workload = legacy_stats_inputs(args.dataset_path, args.dataset_type)
        else:
            raise SystemExit("stats requires --config or --dataset-path")
        report = prepare_and_analyze(dataset, workload, max_samples=args.max_samples)
        if args.output and not args.no_html:
            render_html(report, args.output, title=f"Dataset statistics: {dataset.path}")
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        return 0
    config = load_effective_config(args.config, overrides=args.set)
    if args.command == "validate":
        return 0
    asyncio.run(run_benchmark(config))
    return 0
