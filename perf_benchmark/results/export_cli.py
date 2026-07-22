from __future__ import annotations

import argparse
import os

from perf_benchmark.results.legacy_report_source import canonical_report_database
from perf_benchmark.results.models import (
    DEFAULT_REPORT_FILENAME,
    REPORT_POST_PROCESS_KIND,
    ReportSource,
)
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.store import SqliteResultStore


def add_export_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--source",
        choices=tuple(item.value for item in ReportSource),
        default=ReportSource.SQLITE.value,
    )
    parser.add_argument("--db")
    parser.add_argument("--db-path")
    parser.add_argument("--file")
    parser.add_argument("--host", default=os.getenv("PERF_MYSQL_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PERF_MYSQL_PORT", "3306")))
    parser.add_argument("--user", default=os.getenv("PERF_MYSQL_USER", "root"))
    parser.add_argument("--password", default=os.getenv("PERF_MYSQL_PASSWORD", ""))
    parser.add_argument("--question-label")
    ids = parser.add_mutually_exclusive_group(required=True)
    ids.add_argument("--trial-id")
    ids.add_argument("--run-id", help="export all completed trials for one run")
    ids.add_argument("--run-ids", help="comma-separated run IDs")
    ids.add_argument("--cases", nargs="+", help="legacy alias for run IDs")
    parser.add_argument("--focus", help="put this case/run first")
    parser.add_argument("--metrics", nargs="+", default=[])
    parser.add_argument("--metric-stats", nargs="+", default=[])
    parser.add_argument("--lower-metrics", nargs="+", default=[])
    parser.add_argument("--slo-ttft", type=float)
    parser.add_argument("--slo-decode-tp", type=float)
    parser.add_argument("--offline", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--group-by-run-tag", action="store_true")
    parser.add_argument("--run-tags", nargs="+")
    parser.add_argument("--format", choices=("csv", "xlsx", "html"))
    parser.add_argument("--output")
    parser.add_argument("--csv-output")
    parser.add_argument("--excel-output")


def run_export(args: argparse.Namespace) -> int:
    run_ids = ((args.run_id,) if args.run_id else tuple(args.cases or ())) or tuple(
        item.strip() for item in (args.run_ids or "").split(",") if item.strip()
    )
    if args.focus:
        if args.focus not in run_ids:
            raise SystemExit("--focus must be one of --cases/--run-ids")
        run_ids = (args.focus,) + tuple(item for item in run_ids if item != args.focus)
    outputs = []
    if args.format or args.output:
        outputs.append((args.format or "html", args.output or DEFAULT_REPORT_FILENAME))
    outputs.extend(
        (format, output)
        for format, output in (("csv", args.csv_output), ("xlsx", args.excel_output))
        if output
    )
    if not outputs:
        if args.cases or args.run_id:
            outputs.append(("html", DEFAULT_REPORT_FILENAME))
        else:
            raise SystemExit("export requires --format/--output or a legacy output option")
    metrics = tuple(args.metrics) or (
        (
            "mean_TTFT",
            "mean_TPOT",
            "mean_decode_throughput",
            "mean_E2EL",
            "output_throughput",
        )
        if args.cases and not args.metric_stats
        else ()
    )
    if args.run_id and not args.metrics and not args.metric_stats:
        metrics = tuple("request_throughput output_token_throughput ttft:mean ttft:p95 tpot:mean tpot:p95 decode:mean decode:trimmed_mean_10pct harmonic_decode_throughput e2el:mean e2el:p95".split())
    slo = (
        (
            (args.slo_ttft if args.slo_ttft is not None else 5200.0),
            (args.slo_decode_tp if args.slo_decode_tp is not None else 9.0),
        )
        if args.cases or args.slo_ttft is not None or args.slo_decode_tp is not None
        else None
    )
    with canonical_report_database(args) as database:
        service = ReportService(database)
        if args.group_by_run_tag:
            available = service.run_ids()
            expanded = tuple(
                f"{case}::{tag}"
                for case in run_ids
                for tag in (
                    args.run_tags
                    or sorted(
                        name.split("::", 1)[1] for name in available if name.startswith(f"{case}::")
                    )
                )
                if f"{case}::{tag}" in available
            )
            if not expanded:
                raise ValueError("no matching run tags")
            run_ids = expanded
        for format, output in outputs:
            try:
                if run_ids:
                    service.export_comparison(
                        run_ids,
                        format,
                        output,
                        metrics=metrics,
                        metric_stats=tuple(args.metric_stats),
                        lower_metrics=tuple(args.lower_metrics),
                        slo=slo,
                        title=f"Run {args.run_id} — benchmark report" if args.run_id else None,
                    )
                else:
                    service.export(args.trial_id, format, output)
            except Exception as error:
                if args.source == ReportSource.SQLITE and (run_ids or args.trial_id):
                    for run_id in run_ids or (service.load_trial(args.trial_id).run_id,):
                        SqliteResultStore(database).record_post_process_failure(
                            run_id, REPORT_POST_PROCESS_KIND, error
                        )
                raise
    return 0
