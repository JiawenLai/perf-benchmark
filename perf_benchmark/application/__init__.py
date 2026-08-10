from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from perf_benchmark.config import (
    EffectiveConfig,
    RemoteSyncConfig,
)
from perf_benchmark.application.components import (
    ComponentGraph,
    freeze_plugin_registries,
)
from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.protocols.discovery import preflight_model
from perf_benchmark.application.workload_preparer import PreparationIntent, WorkloadPreparer
from perf_benchmark.application.load_executor import LoadExecutionIntent, LoadExecutor
from perf_benchmark.application.result_processor import ResultProcessingIntent, ResultProcessor
from perf_benchmark.results.result_projection import (
    PersistedRunFactsRef,
    ProjectionContract,
    ResultProjectionRef,
    ResultProjector,
)
from perf_benchmark.results.formulas import FORMULA_VERSION
from perf_benchmark.results.projection_post_process import ProjectionPostProcessor
from perf_benchmark.application.tuner import CapacitySearchSnapshot
from perf_benchmark.application.phase_execution import (
    TrialApplicationResult,
)
from perf_benchmark.results.post_process import PostProcessExecution, deliver_result_sink
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.models import (
    MYSQL_POST_PROCESS_KIND,
    REPORT_POST_PROCESS_KIND,
    TrialSummary,
)
from perf_benchmark.results.metric_points import load_trial_summary_from_metric_points
from perf_benchmark.datasets.preparation import executions as _preparation_executions


@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trials: tuple[TrialApplicationResult, ...]
    result_db: Path
    preparation_execution: _preparation_executions.PreparationSuccessRef
    capacity_search: CapacitySearchSnapshot | None = None
    result_projection: object | None = None

    @property
    def trial_id(self) -> str:
        return self._single().trial_id

    @property
    def summary(self) -> TrialSummary:
        return self._single().summary

    def _single(self) -> TrialApplicationResult:
        if len(self.trials) != 1:
            raise ValueError("run contains multiple trials; use result.trials")
        return self.trials[0]


async def run_benchmark(config: EffectiveConfig) -> ApplicationResult:
    freeze_plugin_registries()
    executions = _preparation_executions.PreparationExecutionStore(
        config.dataset.work_dir / "preparation-executions.db"
    )
    running = await run_blocking(executions.begin)
    scope = None
    preparer = None
    primary_error: BaseException | None = None
    pending_preparation_error: BaseException | None = None
    try:
        target_api_key = os.getenv("PERF_TARGET_API_KEY", "")
        mysql_runtime = (
            RemoteSyncConfig.from_environment(
                connect_timeout_s=config.results.configured_mysql_sink.connect_timeout_s
            )
            if config.results.remote_enabled
            else None
        )
        preparer = WorkloadPreparer(
            preflight_model=preflight_model,
            probe_server_diagnostics=_probe_server_diagnostics,
        )
        execution_plan = await preparer.prepare(PreparationIntent(config, target_api_key))
        scope = execution_plan.scope
        prepared = execution_plan.prepared
        trial_run = execution_plan.trial_run
        preparation_success = await run_blocking(
            executions.succeed,
            running.execution_id,
            artifacts=_preparation_artifact_identities(prepared, trial_run),
        )
        result_processor = ResultProcessor(
            ResultProjector(config.results.database.parent / "result-projections")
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

        load_facts = await LoadExecutor(observe_trial).execute(
            LoadExecutionIntent(
                execution_plan,
                preparation_success,
                target_api_key,
                mysql_runtime,
            )
        )
        run_projection = await result_processor.process(
            ResultProcessingIntent(
                load_facts,
                ProjectionContract(
                    "run-result-v1",
                    FORMULA_VERSION,
                    delivery_kinds=(MYSQL_POST_PROCESS_KIND,)
                    if config.results.remote_enabled
                    else (),
                ),
            )
        )
        projected = _projection_report_result(run_projection)
        result = ApplicationResult(
            run_id=load_facts.run_id,
            trials=projected.trials,
            result_db=config.results.database,
            preparation_execution=preparation_success,
            capacity_search=trial_run.snapshot.capacity_search,
            result_projection=run_projection,
        )
        await _post_process_projection(
            run_projection,
            config,
            execution_plan.component_graph,
            mysql_runtime,
        )
        return result
    except BaseException as error:
        persisted = await run_blocking(executions.get, running.execution_id)
        if persisted.status is not _preparation_executions.PreparationExecutionStatus.RUNNING:
            primary_error = error
            raise
        terminal_error = await run_blocking(executions.fail, running.execution_id, error)
        primary_error = terminal_error
        pending_preparation_error = terminal_error
    finally:
        if scope is None and preparer is not None:
            scope = preparer.scope
        if scope is not None:
            await _release_prepared_scope(
                scope,
                executions,
                running.execution_id,
                primary_error,
            )
    if pending_preparation_error is not None:
        pending_preparation_error.__context__ = None
        raise pending_preparation_error from None
    raise AssertionError("benchmark orchestration reached an invalid state")


def _preparation_artifact_identities(
    prepared, trial_run
) -> tuple[_preparation_executions.PreparationArtifactIdentity, ...]:
    artifacts = [
        _preparation_executions.PreparationArtifactIdentity(
            _preparation_executions.PreparationArtifactKind.PREPARED_DATASET,
            prepared.snapshot_id,
        )
    ]
    artifacts.extend(
        _preparation_executions.PreparationArtifactIdentity(
            _preparation_executions.PreparationArtifactKind.SELECTION,
            selection.selection_id,
        )
        for selection in trial_run.snapshot.selections
    )
    return tuple(artifacts)


async def _release_prepared_scope(
    scope,
    executions: _preparation_executions.PreparationExecutionStore,
    execution_id: str,
    primary_error: BaseException | None,
) -> None:
    raised_cleanup_error: BaseException | None = None
    try:
        await run_blocking(scope.release, primary_error)
    except BaseException as cleanup_error:
        raised_cleanup_error = cleanup_error
    if raised_cleanup_error is not None:
        await _record_cleanup_failure(
            executions,
            execution_id,
            raised_cleanup_error,
            primary_error=(primary_error if primary_error is not None else raised_cleanup_error),
        )
        if primary_error is not None:
            return
        raised_cleanup_error.__cause__ = None
        raised_cleanup_error.__context__ = None
        raise raised_cleanup_error from None
    if scope.cleanup_error is not None:
        await _record_cleanup_failure(
            executions,
            execution_id,
            scope.cleanup_error,
            primary_error=primary_error,
        )


async def _record_cleanup_failure(
    executions: _preparation_executions.PreparationExecutionStore,
    execution_id: str,
    cleanup_error: BaseException,
    *,
    primary_error: BaseException | None,
) -> None:
    try:
        await run_blocking(
            executions.record_cleanup_failure,
            execution_id,
            cleanup_error,
            primary_error=primary_error,
        )
    except BaseException:
        if primary_error is None:
            raise
        if add_note := getattr(primary_error, "add_note", None):
            add_note(
                "failed to persist preparation cleanup diagnostics; "
                f"diagnostics=preparation-execution:{execution_id}"
            )


async def _post_process_projection(
    run_projection: ResultProjectionRef,
    config: EffectiveConfig,
    component_graph: ComponentGraph,
    mysql_runtime: RemoteSyncConfig | None,
) -> None:
    try:
        projection_post_process = ProjectionPostProcessor(
            config.results.database.parent / "result-projections" / "post-process.sqlite3"
        )
    except Exception:
        return
    for reporter in component_graph.plugins("reporter"):
        try:
            await run_blocking(
                projection_post_process.execute,
                run_projection,
                kind=REPORT_POST_PROCESS_KIND,
                implementation_identity=f"{reporter.name}@{reporter.version}",
                config=reporter.config,
                operation=lambda projection, binding=reporter: binding.factory(
                    _projection_report_result(projection), config
                ),
            )
        except Exception:
            continue
    for exporter in component_graph.plugins("exporter"):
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
            continue
    if config.results.remote_enabled:
        binding = component_graph.plugin("result-sink")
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
            pass


def _projection_report_result(projection: ResultProjectionRef):
    with sqlite3.connect(projection.location) as connection:
        return SimpleNamespace(
            run_id=projection.scope_id,
            trials=tuple(
                TrialApplicationResult(
                    trial_id,
                    load_trial_summary_from_metric_points(connection, trial_id),
                    SimpleNamespace(**{**workload_config, "kind": workload_kind}),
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
    component_graph: ComponentGraph, target_api_key: str
) -> dict[str, object]:
    bindings = component_graph.plugins("server-diagnostics")
    probes = {
        binding.name: await collector.probe()
        for binding, collector in zip(
            bindings, tuple(binding.factory.with_api_key(target_api_key) for binding in bindings)
        )
    }
    return {"status": "disabled"} if not probes else {"plugins": probes}
