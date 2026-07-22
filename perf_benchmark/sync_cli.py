from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from perf_benchmark.config import MySqlSyncConfig
from perf_benchmark.results.legacy_report_source import canonical_report_database
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND, ReportSource
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.post_run import PostRunSyncService
from perf_benchmark.results.store import SqliteResultStore


def add_sync_arguments(subparsers) -> None:
    parser = subparsers.add_parser("sync-mysql")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db-file")
    source.add_argument("--db-dir")
    parser.add_argument("--limit", type=int, default=100)


def run_sync(args) -> int:
    paths = [Path(args.db_file)] if args.db_file else sorted(Path(args.db_dir).glob("*.db"))
    if not paths or any(not path.is_file() for path in paths):
        raise ValueError("sync-mysql requires existing SQLite database files")
    config = MySqlSyncConfig()
    sink = MySqlResultSink(
        MySqlConnectionConfig(
            config.host,
            config.port,
            config.user,
            config.password.get_secret_value(),
            config.database,
            config.connect_timeout_s,
        )
    )
    attempted = delivered = failed = 0
    for path in paths:
        source = SimpleNamespace(
            source=ReportSource.SQLITE.value,
            db_path=str(path),
            db=None,
            cases=(),
            question_label=None,
            group_by_run_tag=False,
            run_tags=(),
        )
        with canonical_report_database(source) as database:
            store = SqliteResultStore(database)
            with sqlite3.connect(database) as connection:
                run_ids = [row[0] for row in connection.execute("SELECT run_id FROM runs")]
            for run_id in run_ids:
                store.complete_run(run_id, outbox_kinds=(MYSQL_POST_PROCESS_KIND,))
            summary = PostRunSyncService(store, {MYSQL_POST_PROCESS_KIND: sink}).sync_pending(
                limit=args.limit
            )
            attempted += summary.attempted
            delivered += summary.delivered
            failed += summary.failed
    print(json.dumps({"attempted": attempted, "delivered": delivered, "failed": failed}))
    return 1 if failed else 0
