from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from perf_benchmark.config import (
    EffectiveConfig,
    RemoteSyncConfig,
    SweepTrialPlannerPluginConfig,
)
from perf_benchmark.application.components import (
    ComponentGraph,
    build_component_graph,
    freeze_plugin_registries,
)
from perf_benchmark.application.scheduling import resolve_scheduling_resolution
from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.protocols.discovery import preflight_model
from perf_benchmark.protocols.plugins import (
    build_protocol_client,
)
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
from perf_benchmark.application.tuner import CapacitySearchSnapshot, TrialObservation
from perf_benchmark.application.phase_execution import (
    TrialApplicationResult,
    TrialPhaseExecutor,
)
from perf_benchmark.results.ingestion import (
    PersistedFactIngestion,
)
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.post_process import PostProcessExecution
from perf_benchmark.results.reports import ReportService
from perf_benchmark.results.run_projection import complete_run_projection
from perf_benchmark.results.models import (
    MYSQL_POST_PROCESS_KIND,
    REPORT_POST_PROCESS_KIND,
    TrialSummary,
)
from perf_benchmark.results.repetitions import aggregate_repetitions
from perf_benchmark.results.metric_points import load_trial_summary_from_metric_points
from perf_benchmark.application.provenance import RunProvenance, RunProvenanceInputs
from perf_benchmark.application.preparation_execution import (
    PreparationArtifactKind,
    PreparationArtifactIdentity,
    PreparationExecutionStatus,
    PreparationExecutionStore,
    PreparationSuccessRef,
)




@dataclass(frozen=True, slots=True)
class ApplicationResult:
    run_id: str
    trials: tuple[TrialApplicationResult, ...]
    result_db: Path
    preparation_execution: PreparationSuccessRef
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
    executions = PreparationExecutionStore(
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
        load_result = await LoadExecutor(_run_prepared_benchmark).execute(
            LoadExecutionIntent(
                execution_plan,
                preparation_success,
                target_api_key,
                mysql_runtime,
            )
        )
        result_processor = ResultProcessor(
            ResultProjector(config.results.database.parent / "result-projections")
        )
        run_projection = await result_processor.process(
            ResultProcessingIntent(
                PersistedRunFactsRef(config.results.database, load_result.run_id),
                ProjectionContract("run-result-v1", FORMULA_VERSION),
            )
        )
        result = replace(load_result, result_projection=run_projection)
        await _post_process_projection(
            run_projection,
            config,
            execution_plan.component_graph,
            mysql_runtime,
        )
        return result
    except BaseException as error:
        persisted = await run_blocking(executions.get, running.execution_id)
        if persisted.status is not PreparationExecutionStatus.RUNNING:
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


def _preparation_artifact_identities(prepared, trial_run) -> tuple[PreparationArtifactIdentity, ...]:
    artifacts = [
        PreparationArtifactIdentity(
            PreparationArtifactKind.PREPARED_DATASET,
            prepared.snapshot_id,
        )
    ]
    artifacts.extend(
        PreparationArtifactIdentity(PreparationArtifactKind.SELECTION, selection.selection_id)
        for selection in trial_run.snapshot.selections
    )
    return tuple(artifacts)


async def _release_prepared_scope(
    scope,
    executions: PreparationExecutionStore,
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
            primary_error=(
                primary_error if primary_error is not None else raised_cleanup_error
            ),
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
    executions: PreparationExecutionStore,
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


async def _run_prepared_benchmark(
    config: EffectiveConfig,
    run_id: str,
    prepared,
    component_graph: ComponentGraph,
    trial_run,
    diagnostics_probe: dict[str, object] | None = None,
    *,
    preparation_execution: PreparationSuccessRef,
    target_api_key: str = "",
    mysql_runtime: RemoteSyncConfig | None = None,
) -> ApplicationResult:
    # The preparation graph is credential-free. Bind runtime credentials only at
    # the Load Execution boundary immediately before constructing the client.
    component_graph = build_component_graph(config, target_api_key=target_api_key)
    for binding in component_graph.plugins("server-diagnostics"):
        result = (diagnostics_probe or {}).get("plugins", {}).get(binding.name)
        if result is not None:
            binding.factory.restore_probe(result)
    ingestion = PersistedFactIngestion(
        ResultDatabase(config.results.database),
        batch_size=config.results.batch_size,
        flush_interval_s=config.results.flush_interval_s,
        queue_size=config.results.queue_size,
    )
    result_processor = ResultProcessor(
        ResultProjector(config.results.database.parent / "result-projections")
    )
    facts_reference = PersistedRunFactsRef(ingestion.database.path, run_id)
    preparation = trial_run.snapshot
    plans = preparation.initial_plans
    scheduling_resolutions = {
        plan.trial_id: resolve_scheduling_resolution(plan.workload) for plan in plans
    }
    provenance = RunProvenance.build(
        RunProvenanceInputs(
            config,
            prepared,
            component_graph,
            preparation,
            scheduling_resolutions,
            diagnostics_probe,
        )
    )
    await run_blocking(
        ingestion.begin_run,
        run_id,
        effective_config=config.model_dump(mode="json"),
        manifest=provenance.persistence_facts(),
    )
    planned_workloads, executed_trials, capacity_search, client = {}, {}, None, None
    try:
        client = build_protocol_client(
            config.target,
            timeout_s=config.target.protocol.timeout_s,
            max_connections=preparation.max_in_flight_requests
            or max(
                getattr(workload, "max_in_flight_requests", None)
                or getattr(workload, "concurrency", 1)
                for workload in (tuple(plan.workload for plan in plans) or (config.workload,))
            ),
            protocol=component_graph.plugin("protocol-client"),
            middlewares=tuple(
                item.factory for item in component_graph.plugins("request-middleware")
            ),
            api_key=target_api_key,
        )
        phase_executor = TrialPhaseExecutor(
            run_id=run_id,
            config=config,
            ingestion=ingestion,
            client=client,
            component_graph=component_graph,
            scheduling_resolutions=scheduling_resolutions,
            server_diagnostics=tuple(
                item.factory for item in component_graph.plugins("server-diagnostics")
            ),
        )

        while (entry := await run_blocking(trial_run.next_entry)) is not None:
            planned_workloads[entry.plan.trial_id] = entry.plan.workload
            trial = await phase_executor.execute(entry.plan, entry.selection)
            executed_trials[trial.trial_id] = trial
            if trial.summary is not None:
                trial_projection = await result_processor.process(
                    ResultProcessingIntent(
                        facts_reference,
                        ProjectionContract(
                            "trial-result-v1",
                            FORMULA_VERSION,
                            scope="trial",
                        ),
                        trial_id=trial.trial_id,
                    )
                )
                trial_run.record(
                    entry,
                    TrialObservation(
                        trial.summary.capacity.passed,
                        trial.summary.sweep_guard.passed,
                        await result_processor.metric_values(trial_projection),
                        trial.summary.capacity_qualified
                        and trial.summary.sweep_qualified,
                    ),
                )
        capacity_search = trial_run.snapshot.capacity_search
        if isinstance(config.trials, SweepTrialPlannerPluginConfig):
            await run_blocking(
                aggregate_repetitions,
                ingestion.database,
                run_id,
                min_valid_repetitions=config.trials.min_valid_repetitions,
                expected_repetitions=config.trials.repetitions,
                seed=getattr(config.workload, "seed", 2024),
            )
        await run_blocking(
            complete_run_projection,
            ingestion.database,
            run_id,
            (MYSQL_POST_PROCESS_KIND,) if config.results.remote_enabled else (),
        )
        trials = await run_blocking(
            _load_persisted_trials, ingestion.database, planned_workloads, executed_trials
        )
    except BaseException as error:
        await run_blocking(
            ingestion.interrupt_run,
            run_id,
            _redacted_runtime_error(error, target_api_key, mysql_runtime),
        )
        raise
    finally:
        if client is not None:
            await client.close()
    return ApplicationResult(
        run_id=run_id,
        trials=tuple(trials),
        result_db=config.results.database,
        preparation_execution=preparation_execution,
        capacity_search=capacity_search,
        result_projection=None,
    )


async def _post_process_projection(
    run_projection: ResultProjectionRef,
    config: EffectiveConfig,
    component_graph: ComponentGraph,
    mysql_runtime: RemoteSyncConfig | None,
) -> None:
    projection_post_process = ProjectionPostProcessor(
        config.results.database.parent / "result-projections" / "post-process.sqlite3"
    )
    for reporter in component_graph.plugins("reporter"):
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
    for exporter in component_graph.plugins("exporter"):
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
                    None,
                )
                for (trial_id,) in connection.execute(
                    "SELECT trial_id FROM trials WHERE run_id = ? ORDER BY trial_id",
                    (projection.scope_id,),
                )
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
    binding.factory(config).deliver(json.loads(row[0]), execution)


def _redacted_runtime_error(
    error: BaseException,
    target_api_key: str,
    mysql_runtime: RemoteSyncConfig | None,
) -> RuntimeError:
    message = str(error)
    values = [target_api_key]
    if mysql_runtime is not None:
        values.extend(
            (
                mysql_runtime.host,
                str(mysql_runtime.port),
                mysql_runtime.user,
                mysql_runtime.password,
                mysql_runtime.database,
            )
        )
    for value in filter(None, values):
        message = message.replace(value, "[redacted]")
    return RuntimeError(message)


async def _probe_server_diagnostics(component_graph: ComponentGraph) -> dict[str, object]:
    probes = {}
    for binding in component_graph.plugins("server-diagnostics"):
        probes[binding.name] = await binding.factory.probe()
    return {"status": "disabled"} if not probes else {"plugins": probes}


def _load_persisted_trials(database, planned_workloads, executed_trials):
    with database.connect() as connection:
        return [
            executed_trials.get(trial_id)
            or TrialApplicationResult(
                trial_id, load_trial_summary_from_metric_points(connection, trial_id), workload
            )
            for trial_id, workload in planned_workloads.items()
        ]
