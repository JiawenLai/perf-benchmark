from __future__ import annotations

import json
from pathlib import Path

from perf_benchmark.cli.errors import CliInputError
from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.post_run import result_sink_binding
from perf_benchmark.results.post_process import PostProcessExecutions, ResolvedResultSink
from perf_benchmark.results.reports import ReportQueryService
from perf_benchmark.results.run_projection import complete_run_projection


def add_sync_arguments(subparsers) -> None:
    parser = subparsers.add_parser("sync", help="deliver pending MySQL outbox entries")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db-file")
    source.add_argument("--db-dir")
    parser.add_argument("--limit", type=int, default=100)


def run_sync(args) -> int:
    if args.limit <= 0:
        raise CliInputError("sync --limit must be positive")
    paths = [Path(args.db_file)] if args.db_file else sorted(Path(args.db_dir).glob("*.db"))
    if not paths or any(not path.is_file() for path in paths):
        raise CliInputError("sync requires existing SQLite database files")
    config = RemoteSyncConfig.from_environment()
    binding = result_sink_binding(MYSQL_POST_PROCESS_KIND, config)
    deliver = binding.factory(config).deliver
    attempted = delivered = failed = 0
    for path in paths:
        database = ResultDatabase(path)
        executions = PostProcessExecutions(database)
        for run_id in ReportQueryService(path).run_ids_in_database_order():
            complete_run_projection(database, run_id, (MYSQL_POST_PROCESS_KIND,))
        summary = executions.sync_pending(
            {
                MYSQL_POST_PROCESS_KIND: ResolvedResultSink(binding, deliver)
            },
            limit=args.limit,
        )
        attempted += summary.attempted
        delivered += summary.delivered
        failed += summary.failed
    print(json.dumps({"attempted": attempted, "delivered": delivered, "failed": failed}))
    return 1 if failed else 0
