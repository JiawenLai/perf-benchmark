from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.post_run import (
    PostRunSyncService,
    ResolvedResultSink,
    build_result_sink,
    result_sink_binding,
)
from perf_benchmark.results.store import SqliteResultStore


def add_sync_arguments(subparsers) -> None:
    parser = subparsers.add_parser("sync-remote")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db-file")
    source.add_argument("--db-dir")
    parser.add_argument("--limit", type=int, default=100)


def run_sync(args) -> int:
    paths = [Path(args.db_file)] if args.db_file else sorted(Path(args.db_dir).glob("*.db"))
    if not paths or any(not path.is_file() for path in paths):
        raise ValueError("sync-remote requires existing SQLite database files")
    config = RemoteSyncConfig()
    binding = result_sink_binding(MYSQL_POST_PROCESS_KIND, config)
    sink = build_result_sink(MYSQL_POST_PROCESS_KIND, config)
    attempted = delivered = failed = 0
    for path in paths:
        store = SqliteResultStore(path)
        with sqlite3.connect(path) as connection:
            run_ids = [row[0] for row in connection.execute("SELECT run_id FROM runs")]
        for run_id in run_ids:
            store.complete_run(run_id, outbox_kinds=(MYSQL_POST_PROCESS_KIND,))
        summary = PostRunSyncService(
            store, {MYSQL_POST_PROCESS_KIND: ResolvedResultSink(binding, sink)}
        ).sync_pending(limit=args.limit)
        attempted += summary.attempted
        delivered += summary.delivered
        failed += summary.failed
    print(json.dumps({"attempted": attempted, "delivered": delivered, "failed": failed}))
    return 1 if failed else 0
