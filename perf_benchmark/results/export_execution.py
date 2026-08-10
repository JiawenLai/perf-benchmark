from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.results.models import REPORT_POST_PROCESS_KIND
from perf_benchmark.results.projection_post_process import ProjectionPostProcessor
from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjector,
)
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.run_status import validate_run_ids
from perf_benchmark.results.schema import ResultDatabase


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def execute_export(
    database: str | Path,
    binding: PluginBinding,
    output: str | Path,
    *,
    trial_id: str | None = None,
    run_ids: tuple[str, ...] = (),
    options: Mapping[str, object] | None = None,
) -> Path:
    if binding.category != "exporter":
        raise ValueError(f"expected exporter binding, got {binding.category!r}")
    if (trial_id is None) == (not run_ids):
        raise ValueError("export requires exactly one Trial scope or Run scope")
    service = ReportService(database)
    affected = run_ids or (service.load_trial(trial_id).run_id,)
    unique_affected = tuple(dict.fromkeys(affected))
    include_interrupted = bool((options or {}).get("include_interrupted", False))
    validate_run_ids(service.database, affected, include_interrupted=include_interrupted)
    projector = ResultProjector(Path(database).parent / "result-projections")
    post_process = ProjectionPostProcessor(
        Path(database).parent / "result-projections" / "post-process.sqlite3"
    )
    projections = {}
    for run_id in unique_affected:
        projections[run_id] = projector.project(
            PersistedRunFactsRef(Path(database), run_id),
            ProjectionContract(
                "run-result-v1",
                FORMULA_VERSION,
                diagnostic=include_interrupted,
            ),
        )
    invocation = {
        "format": binding.name,
        "output": str(output),
        "comparison": bool(run_ids),
        **dict(options or {}),
    }
    if run_ids and len(unique_affected) != len(run_ids):
        projection = projections[unique_affected[0]]

        def operation(_projection):
            raise ValueError("comparison requires unique run IDs")

        post_process.execute(
            projection,
            kind=REPORT_POST_PROCESS_KIND,
            implementation_identity=f"{binding.name}@{binding.version}",
            config=invocation,
            operation=operation,
        )
        raise ValueError("comparison requires unique run IDs")
    if run_ids:
        values = dict(options or {})

        def operation(_projection):
            with TemporaryDirectory(prefix="comparison-projection-") as directory:
                comparison_database = _combine_projections(
                    tuple(projections[run_id] for run_id in unique_affected),
                    Path(directory) / "comparison.sqlite3",
                )
                return ReportService(comparison_database).export_comparison(
                    run_ids,
                    binding.name,
                    output,
                    metrics=tuple(values.get("metrics", ())),
                    metric_stats=tuple(values.get("metric_stats", ())),
                    lower_metrics=tuple(values.get("lower_metrics", ())),
                    quality_limits=values.get("quality_limits"),
                    title=values.get("title"),
                    plugin=binding,
                    include_interrupted=include_interrupted,
                )

        def operation_for(index: int):
            if index == 0:
                return operation
            return lambda _projection: output
    else:
        def operation(projection):
            return ReportService(projection.location).export(
                trial_id,
                binding.name,
                output,
                binding,
                include_interrupted=include_interrupted,
            )

    if run_ids:
        for index, run_id in enumerate(unique_affected):
            post_process.execute(
                projections[run_id],
                kind=REPORT_POST_PROCESS_KIND,
                implementation_identity=f"{binding.name}@{binding.version}",
                config=invocation,
                operation=operation_for(index),
            )
    else:
        post_process.execute(
            projections[affected[0]],
            kind=REPORT_POST_PROCESS_KIND,
            implementation_identity=f"{binding.name}@{binding.version}",
            config=invocation,
            operation=operation,
        )
    return Path(output)


_FACT_TABLES = (
    "runs", "run_artifacts", "trials", "logical_requests", "request_results",
    "arrival_facts", "scheduling_facts", "session_results", "metric_samples", "metric_points",
)


def _combine_projections(projections, target: Path) -> Path:
    database = ResultDatabase(target)
    with database.connect() as output:
        for projection in projections:
            with sqlite3.connect(projection.location) as source:
                for table in _FACT_TABLES:
                    columns = tuple(row[1] for row in source.execute(f"PRAGMA table_info({table})"))
                    values = source.execute(f"SELECT * FROM {table}").fetchall()
                    if not values:
                        continue
                    names = ", ".join(f'"{column}"' for column in columns)
                    placeholders = ", ".join("?" for _ in columns)
                    output.executemany(
                        f"INSERT OR IGNORE INTO {table} ({names}) VALUES ({placeholders})",
                        values,
                    )
    return target
