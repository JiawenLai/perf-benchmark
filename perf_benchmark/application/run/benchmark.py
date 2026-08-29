from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.config.benchmark_definition import BenchmarkCompilation
from perf_benchmark.application.composition.assembly import PluginGraph
from perf_benchmark.application.run.async_runtime import run_blocking
from perf_benchmark.protocols.discovery import preflight_model
from perf_benchmark.application.preparation.workload_preparer import (
    PreparationIntent,
    WorkloadPreparer,
)
from perf_benchmark.application.execution.load_executor import LoadExecutionIntent, LoadExecutor
from perf_benchmark.application.observability.observation_exposition import ObservationExposition
from perf_benchmark.application.execution.result_processor import (
    ResultProcessingIntent,
    ResultProcessor,
)
from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjectionRef,
    ResultProjector,
)
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.projection_post_process import ProjectionPostProcessor
from perf_benchmark.application.execution.tuner import CapacitySearchSnapshot
from perf_benchmark.application.execution.phase_execution import (
    TrialApplicationResult,
)
from perf_benchmark.results.post_process import PostProcessExecution, deliver_result_sink
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.models import (
    MYSQL_POST_PROCESS_KIND,
    REPORT_POST_PROCESS_KIND,
    TrialReportSummary,
)
from perf_benchmark.results.metric_points import load_trial_report_summary_from_metric_points
from perf_benchmark.protocols.api_keys import build_api_key_selector, load_api_keys

_OPTIONAL_ACTIVATION = "optional"
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trials: tuple[TrialApplicationResult, ...]
    result_db: Path
    capacity_search: CapacitySearchSnapshot | None = None
    result_projection: object | None = None

    @property
    def trial_id(self) -> str:
        return self._single().trial_id

    @property
    def summary(self) -> TrialReportSummary:
        return self._single().summary

    def _single(self) -> TrialApplicationResult:
        if len(self.trials) != 1:
            raise ValueError("run contains multiple trials; use result.trials")
        return self.trials[0]


async def run_benchmark(
    compiled: BenchmarkCompilation, *, run_id: str | None = None
) -> ApplicationResult:
    scope = None
    execution_plan = None
    preparer = None
    primary_error: BaseException | None = None
    chassis = compiled.chassis
    target = compiled.protocol.target
    dataset = compiled.dataset.config
    dataset_plugin = compiled.plugin("dataset").plugin
    workload = compiled.workload
    result_sinks = compiled.plugins("result-sink")
    exposition = ObservationExposition(chassis.quality.observation_exposition)
    _LOG.info(
        "benchmark_run_begin requested_run_id=%s dataset=%s workload=%s target=%s",
        run_id,
        dataset_plugin,
        workload.workload.kind,
        target.base_url,
    )
    try:
        exposition.start()
        _LOG.debug("observation_exposition_started")
        target_api_keys = load_api_keys()
        target_api_key = target_api_keys[0] if target_api_keys else str()
        api_key_selector = build_api_key_selector(
            target_api_keys, target.protocol, global_seed=chassis.seed
        )
        mysql_runtime = (
            RemoteSyncConfig.from_environment(
                connect_timeout_s=float(result_sinks[0].config.get("connect_timeout_s", 5.0))
            )
            if result_sinks
            else None
        )
        preparer = WorkloadPreparer(
            preflight_model=preflight_model,
            probe_server_diagnostics=_probe_server_diagnostics,
        )
        _LOG.debug("workload_prepare_begin")
        execution_plan = await preparer.prepare(PreparationIntent(compiled, target_api_key, run_id))
        _LOG.debug("workload_prepare_complete run_id=%s", execution_plan.run_id)
        scope = execution_plan.scope
        trial_run = execution_plan.trial_run
        result_processor = ResultProcessor(
            ResultProjector(chassis.fact_store.database.parent / "result-projections")
        )

        async def observe_trial(facts: PersistedRunFactsRef, trial_id: str):
            projection = await result_processor.process(
                ResultProcessingIntent(
                    facts,
                    ProjectionContract(
                        "trial-result-v1",
                        FORMULA_VERSION,
                        scope="trial",
                    ),
                    trial_id=trial_id,
                )
            )
            return await result_processor.trial_observation(projection)

        _LOG.debug("load_execute_begin run_id=%s", execution_plan.run_id)
        load_facts = await LoadExecutor(observe_trial).execute(
            LoadExecutionIntent(
                execution_plan,
                target_api_key,
                mysql_runtime,
                target_api_keys,
                api_key_selector,
                exposition,
            )
        )
        _LOG.debug("result_projection_begin run_id=%s", load_facts.run_id)
        run_projection = await result_processor.process(
            ResultProcessingIntent(
                load_facts,
                ProjectionContract(
                    "run-result-v1",
                    FORMULA_VERSION,
                    delivery_kinds=(MYSQL_POST_PROCESS_KIND,) if result_sinks else (),
                ),
            )
        )
        projected = _projection_report_result(run_projection)
        result = ApplicationResult(
            run_id=load_facts.run_id,
            trials=projected.trials,
            result_db=chassis.fact_store.database,
            capacity_search=trial_run.snapshot.capacity_search,
            result_projection=run_projection,
        )
        _LOG.debug("post_process_begin run_id=%s", result.run_id)
        await _post_process_projection(
            run_projection,
            execution_plan.config,
            execution_plan.plugin_graph,
            mysql_runtime,
        )
        _LOG.info("benchmark_run_complete run_id=%s trials=%s", result.run_id, len(result.trials))
        return result
    except BaseException as error:
        primary_error = error
        _LOG.error(
            "benchmark_run_failed requested_run_id=%s error_type=%s",
            run_id,
            type(error).__name__,
            exc_info=True,
        )
        raise
    finally:
        if execution_plan is not None:
            await run_blocking(execution_plan.release, primary_error)
        elif scope is None and preparer is not None:
            scope = preparer.scope
        if execution_plan is None and scope is not None:
            await _release_prepared_scope(
                scope,
                primary_error,
            )
        exposition.stop()
        _LOG.info(
            "benchmark_run_cleanup_complete run_id=%s primary_error=%s",
            None if execution_plan is None else execution_plan.run_id,
            None if primary_error is None else type(primary_error).__name__,
        )


async def _release_prepared_scope(
    scope,
    primary_error: BaseException | None,
) -> None:
    raised_cleanup_error: BaseException | None = None
    try:
        await run_blocking(scope.release, primary_error)
    except BaseException as cleanup_error:
        raised_cleanup_error = cleanup_error
    if raised_cleanup_error is not None:
        if primary_error is not None:
            return
        raised_cleanup_error.__cause__ = None
        raised_cleanup_error.__context__ = None
        raise raised_cleanup_error from None


async def _post_process_projection(
    run_projection: ResultProjectionRef,
    config,
    plugin_graph: PluginGraph,
    mysql_runtime: RemoteSyncConfig | None,
) -> None:
    try:
        projection_post_process = ProjectionPostProcessor(
            config.fact_store.database.parent / "result-projections" / "post-process.sqlite3"
        )
    except Exception:
        return
    for reporter in plugin_graph.plugins("reporter"):
        try:
            await run_blocking(
                projection_post_process.execute,
                run_projection,
                kind=REPORT_POST_PROCESS_KIND,
                implementation_identity=f"{reporter.name}@{reporter.version}",
                config=reporter.config,
                operation=lambda projection, binding=reporter: binding.provider(
                    _projection_report_result(projection), config
                ),
            )
        except Exception:
            if reporter.criticality == _OPTIONAL_ACTIVATION:
                continue
            raise
    for exporter in plugin_graph.plugins("exporter"):
        try:
            await run_blocking(
                projection_post_process.execute,
                run_projection,
                kind="export",
                implementation_identity=f"{exporter.name}@{exporter.version}",
                config=exporter.config,
                operation=lambda projection, binding=exporter: ReportService(
                    projection.location
                ).export_comparison(
                    (projection.scope_id,),
                    binding.name,
                    binding.config["output"],
                    plugin=binding,
                ),
            )
        except Exception:
            if exporter.criticality == _OPTIONAL_ACTIVATION:
                continue
            raise
    if plugin_graph.plugins("result-sink"):
        binding = plugin_graph.plugin("result-sink")
        try:
            await run_blocking(
                projection_post_process.execute_delivery,
                run_projection,
                kind=MYSQL_POST_PROCESS_KIND,
                implementation_identity=f"{binding.name}@{binding.version}",
                config=binding.config,
                payload={"run_id": run_projection.scope_id},
                operation=lambda projection: _deliver_projection_mysql(
                    projection, mysql_runtime, binding
                ),
            )
        except Exception:
            if binding.criticality == _OPTIONAL_ACTIVATION:
                return
            raise


def _projection_report_result(projection: ResultProjectionRef):
    with sqlite3.connect(projection.location) as connection:
        return SimpleNamespace(
            run_id=projection.scope_id,
            trials=tuple(
                TrialApplicationResult(
                    trial_id,
                    load_trial_report_summary_from_metric_points(connection, trial_id),
                    SimpleNamespace(**{**workload_config, "kind": workload_kind}),  # type: ignore[arg-type]
                )
                for trial_id, workload_kind, workload_config_json in connection.execute(
                    "SELECT trial_id, workload_kind, workload_config_json "
                    "FROM trials WHERE run_id = ? ORDER BY trial_id",
                    (projection.scope_id,),
                )
                for workload_config in (json.loads(workload_config_json),)
            ),
            result_db=projection.location,
            capacity_search=None,
        )


def _deliver_projection_mysql(projection: ResultProjectionRef, config, binding) -> None:
    with sqlite3.connect(projection.location) as connection:
        row = connection.execute(
            "SELECT payload_json FROM result_outbox WHERE run_id = ? AND kind = ?",
            (projection.scope_id, MYSQL_POST_PROCESS_KIND),
        ).fetchone()
    if row is None:
        raise RuntimeError("Result Projection has no remote delivery payload")
    execution = PostProcessExecution(
        uuid.uuid4().hex,
        projection.scope_id,
        MYSQL_POST_PROCESS_KIND,
        binding.name,
        binding.version,
        json.dumps(dict(binding.config), sort_keys=True, separators=(",", ":")),
    )
    deliver_result_sink(binding, config, json.loads(row[0]), execution)


async def _probe_server_diagnostics(
    plugin_graph: PluginGraph, target_api_key: str
) -> dict[str, object]:
    bindings = plugin_graph.plugins("target-diagnostics")
    probes: dict[str, object] = {}
    for binding in bindings:
        collector = binding.provider.with_api_key(target_api_key)
        try:
            probes[binding.name] = await collector.probe()
        except Exception as error:
            probes[binding.name] = {
                "status": "unavailable",
                "reason": type(error).__name__,
            }
    return {"status": "disabled"} if not probes else {"plugins": probes}
