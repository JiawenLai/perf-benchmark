from __future__ import annotations

import argparse

from perf_benchmark.results.models import (
    DEFAULT_REPORT_FILENAME,
    REPORT_POST_PROCESS_KIND,
)
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.store import SqliteResultStore


def add_export_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", required=True, help="canonical SQLite result database")
    ids = parser.add_mutually_exclusive_group(required=True)
    ids.add_argument("--trial-id")
    ids.add_argument("--run-id", help="export all completed trials for one run")
    ids.add_argument("--run-ids", help="comma-separated run IDs")
    parser.add_argument("--focus-run-id", help="put this run first in a comparison")
    parser.add_argument("--metrics", nargs="+", default=[])
    parser.add_argument("--metric-stats", nargs="+", default=[])
    parser.add_argument("--lower-metrics", nargs="+", default=[])
    parser.add_argument("--ttft-limit-ms", type=float)
    parser.add_argument("--decode-min-tokens-per-second", type=float)
    parser.add_argument("--group-by-run-tag", action="store_true")
    parser.add_argument("--run-tags", nargs="+")
    parser.add_argument("--format", choices=("csv", "xlsx", "html"))
    parser.add_argument("--output")
    parser.add_argument("--csv-output")
    parser.add_argument("--excel-output")


def run_export(args: argparse.Namespace) -> int:
    run_ids = (args.run_id,) if args.run_id else tuple(
        item.strip() for item in (args.run_ids or "").split(",") if item.strip()
    )
    if args.focus_run_id:
        if args.focus_run_id not in run_ids:
            raise SystemExit("--focus-run-id must be one of --run-id/--run-ids")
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
        available = service.run_ids()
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
            raise ValueError("no matching run tags")
        run_ids = expanded
    for format_name, output in outputs:
        try:
            if run_ids:
                service.export_comparison(
                    run_ids,
                    format_name,
                    output,
                    metrics=metrics,
                    metric_stats=tuple(args.metric_stats),
                    lower_metrics=tuple(args.lower_metrics),
                    quality_limits=quality_limits,
                    title=f"Run {args.run_id} — benchmark report" if args.run_id else None,
                )
            else:
                service.export(args.trial_id, format_name, output)
        except Exception as error:
            if run_ids or args.trial_id:
                for run_id in run_ids or (service.load_trial(args.trial_id).run_id,):
                    SqliteResultStore(args.db).record_post_process_failure(
                        run_id,
                        REPORT_POST_PROCESS_KIND,
                        error,
                    )
            raise
    return 0
