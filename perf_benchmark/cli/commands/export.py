from __future__ import annotations

import argparse
import json

from perf_benchmark.cli.errors import CliInputError
from perf_benchmark.results.export_execution import file_sha256
from perf_benchmark.results.models import DEFAULT_REPORT_FILENAME
from perf_benchmark.results.export_execution import execute_export
from perf_benchmark.results.reports import EXPORTERS, ReportService, exporter_bindings


def add_export_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", required=True, help="canonical SQLite result database")
    ids = parser.add_mutually_exclusive_group(required=True)
    ids.add_argument("--trial-id")
    ids.add_argument("--run-id", help="export all completed trials for one run")
    ids.add_argument("--run-ids", help="comma-separated run IDs")
    parser.add_argument(
        "--include-interrupted",
        action="store_true",
        help="include interrupted Runs for audit export; not valid for formal comparison",
    )
    parser.add_argument("--focus-run-id", help="put this run first in a comparison")
    parser.add_argument("--metrics", nargs="+", default=[])
    parser.add_argument("--metric-stats", nargs="+", default=[])
    parser.add_argument("--lower-metrics", nargs="+", default=[])
    parser.add_argument("--ttft-limit-ms", type=float)
    parser.add_argument("--decode-min-tokens-per-second", type=float)
    parser.add_argument("--group-by-run-tag", action="store_true")
    parser.add_argument("--run-tags", nargs="+")
    parser.add_argument("--format", choices=EXPORTERS.names())
    parser.add_argument("--output")
    parser.add_argument("--csv-output")
    parser.add_argument("--excel-output")


def run_export(args: argparse.Namespace) -> int:
    run_ids = (args.run_id,) if args.run_id else tuple(
        item.strip() for item in (args.run_ids or "").split(",") if item.strip()
    )
    if args.focus_run_id:
        if args.focus_run_id not in run_ids:
            raise CliInputError("--focus-run-id must be one of --run-id/--run-ids")
        run_ids = (args.focus_run_id,) + tuple(
            item for item in run_ids if item != args.focus_run_id
        )
    outputs = []
    if args.format or args.output:
        outputs.append((args.format or "html", args.output or DEFAULT_REPORT_FILENAME))
    outputs.extend(
        (format_name, output)
        for format_name, output in (("csv", args.csv_output), ("xlsx", args.excel_output))
        if output
    )
    if not outputs:
        outputs.append(("html", DEFAULT_REPORT_FILENAME))
    plugins = {
        item.name: item
        for item in exporter_bindings(
            tuple(dict.fromkeys(name for name, _output in outputs)), comparison=bool(run_ids)
        )
    }
    metrics = tuple(args.metrics) or (
        tuple(
            "request_throughput output_token_throughput ttft:mean ttft:p95 "
            "tpot:mean tpot:p95 decode:mean decode:trimmed_mean_10pct "
            "harmonic_decode_throughput e2el:mean e2el:p95".split()
        )
        if args.run_id
        else ()
    )
    quality_limits = (
        (
            args.ttft_limit_ms if args.ttft_limit_ms is not None else 5200.0,
            args.decode_min_tokens_per_second
            if args.decode_min_tokens_per_second is not None
            else 9.0,
        )
        if args.ttft_limit_ms is not None or args.decode_min_tokens_per_second is not None
        else None
    )
    service = ReportService(args.db)
    if args.group_by_run_tag:
        available = service.run_ids(include_interrupted=args.include_interrupted)
        expanded = tuple(
            f"{run_id}::{tag}"
            for run_id in run_ids
            for tag in (
                args.run_tags
                or sorted(
                    name.split("::", 1)[1]
                    for name in available
                    if name.startswith(f"{run_id}::")
                )
            )
            if f"{run_id}::{tag}" in available
        )
        if not expanded:
            raise CliInputError("no matching run tags")
        run_ids = expanded
    artifacts = []
    try:
        for format_name, output in outputs:
            plugin = plugins[format_name]
            artifact = execute_export(
                args.db,
                plugin,
                output,
                trial_id=None if run_ids else args.trial_id,
                run_ids=run_ids,
                options={
                    "metrics": metrics,
                    "metric_stats": tuple(args.metric_stats),
                    "lower_metrics": tuple(args.lower_metrics),
                    "quality_limits": quality_limits,
                    "title": f"Run {args.run_id} - benchmark report" if args.run_id else None,
                    "include_interrupted": args.include_interrupted,
                },
            )
            artifacts.append(
                {
                    "format": format_name,
                    "path": str(artifact),
                    "sha256": file_sha256(artifact),
                }
            )
    except ValueError as error:
        raise CliInputError(str(error)) from error
    print(json.dumps({"artifacts": artifacts}, ensure_ascii=False))
    return 0
