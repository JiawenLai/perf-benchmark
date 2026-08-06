from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path

from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.results.models import REPORT_POST_PROCESS_KIND
from perf_benchmark.results.post_process import PostProcessExecutions
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.run_status import validate_run_ids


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
    include_interrupted = bool((options or {}).get("include_interrupted", False))
    validate_run_ids(service.database, affected, include_interrupted=include_interrupted)
    executions = PostProcessExecutions(ResultDatabase(database))
    started = {}
    invocation = {"format": binding.name, "output": str(output), **dict(options or {})}
    try:
        for run_id in dict.fromkeys(affected):
            started[run_id] = executions.start(
                run_id, REPORT_POST_PROCESS_KIND, binding, invocation=invocation
            )
        if run_ids:
            values = dict(options or {})
            service.export_comparison(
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
        else:
            service.export(
                trial_id,
                binding.name,
                output,
                binding,
                include_interrupted=include_interrupted,
            )
        artifact = Path(output)
        artifact_hash = file_sha256(artifact)
        for execution in started.values():
            executions.complete(
                execution,
                artifact_path=str(artifact),
                artifact_hash=artifact_hash,
            )
        return artifact
    except Exception as error:
        for execution in started.values():
            try:
                executions.fail(execution, error)
            except RuntimeError:
                pass
        raise
