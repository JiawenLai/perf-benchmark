from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import replace
from pathlib import Path

from perf_benchmark.cli.errors import CliInputError
from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.core.diagnostics import redacted_error
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.plugins.host.catalog import frozen_catalog
from perf_benchmark.plugins.host.activation import PluginActivation
from perf_benchmark.results.post_process import PostProcessExecution, deliver_result_sink
from perf_benchmark.results.projection_post_process import ProjectionPostProcessor
from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjector,
)
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.schema import ResultDatabase




def result_sink_binding(name: str, config: RemoteSyncConfig) -> PluginActivation:
    catalog = frozen_catalog()
    activation = catalog.activate(
        {
            "name": name,
            "plugin": f"{name}-result-sink",
            "config": {"connect_timeout_s": config.connect_timeout_s},
        },
        expected_scope="execution",
    )
    return replace(activation, factory=catalog.create_provider(activation, "result-sink", None))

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
    binding = result_sink_binding("mysql", config)
    attempted = delivered = failed = 0
    for path in paths:
        database = ResultDatabase(path)
        projector = ResultProjector(path.parent / "result-projections")
        post_process = ProjectionPostProcessor(
            path.parent / "result-projections" / "post-process.sqlite3"
        )
        pending = []
        with database.connect() as connection:
            pending = connection.execute(
                "SELECT outbox_id, run_id FROM result_outbox "
                "WHERE kind=? AND status='pending' ORDER BY outbox_id LIMIT ?",
                (MYSQL_POST_PROCESS_KIND, args.limit),
            ).fetchall()
        delivered_for_database = 0
        for outbox_id, run_id in pending:
            projection = projector.project(
                PersistedRunFactsRef(path, run_id),
                ProjectionContract(
                    "run-result-v1",
                    FORMULA_VERSION,
                    delivery_kinds=(MYSQL_POST_PROCESS_KIND,),
                ),
            )
            attempted += 1
            with sqlite3.connect(projection.location) as connection:
                row = connection.execute(
                    "SELECT payload_json FROM result_outbox WHERE run_id=? AND kind=?",
                    (run_id, MYSQL_POST_PROCESS_KIND),
                ).fetchone()
            if row is None:
                raise RuntimeError("Result Projection has no remote delivery payload")
            payload = json.loads(row[0])

            def operation(_projection, *, run_id=run_id, payload=payload):
                execution = PostProcessExecution(
                    uuid.uuid4().hex,
                    run_id,
                    MYSQL_POST_PROCESS_KIND,
                    binding.name,
                    binding.version,
                    json.dumps(dict(binding.config), sort_keys=True, separators=(",", ":")),
                )
                deliver_result_sink(binding, config, payload, execution)
                return None

            try:
                post_process.execute_delivery(
                    projection,
                    kind=MYSQL_POST_PROCESS_KIND,
                    implementation_identity=f"{binding.name}@{binding.version}",
                    config=binding.config,
                    payload=payload,
                    operation=operation,
                )
            except Exception as error:
                failed += 1
                with database.connect() as connection:
                    connection.execute(
                        "UPDATE result_outbox SET attempts=attempts+1, last_error=? "
                        "WHERE outbox_id=? AND status='pending'",
                        (redacted_error(error), outbox_id),
                    )
                continue
            with database.connect() as connection:
                connection.execute(
                    "UPDATE result_outbox SET status='delivered', attempts=attempts+1, "
                    "last_error=NULL, payload_json='{}', delivered_at=CURRENT_TIMESTAMP "
                    "WHERE outbox_id=? AND status='pending'",
                    (outbox_id,),
                )
            delivered += 1
            delivered_for_database += 1
    print(json.dumps({"attempted": attempted, "delivered": delivered, "failed": failed}))
    return 1 if failed else 0
