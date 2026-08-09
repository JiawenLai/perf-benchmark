"""Async Load Execution boundary over one frozen Execution Plan."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable

from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.application.components import build_component_graph
from perf_benchmark.application.phase_execution import TrialPhaseExecutor
from perf_benchmark.datasets.preparation.executions import PreparationSuccessRef
from perf_benchmark.datasets.preparation.routes import route_profile_binding
from perf_benchmark.application.provenance import RunProvenance, RunProvenanceInputs
from perf_benchmark.application.scheduling import resolve_scheduling_resolution
from perf_benchmark.application.tuner import TrialObservation
from perf_benchmark.application.workload_preparer import ExecutionPlan
from perf_benchmark.application.trial_assembly import canonical_execution_workload
from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.protocols.plugins import build_protocol_client
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.result_projection import PersistedRunFactsRef
from perf_benchmark.results.run_projection import complete_run_facts
from perf_benchmark.results.schema import ResultDatabase


TrialResultObserver = Callable[[PersistedRunFactsRef, str], Awaitable[TrialObservation]]


@dataclass(frozen=True, slots=True)
class LoadExecutionIntent:
    plan: ExecutionPlan
    preparation_execution: PreparationSuccessRef
    target_api_key: str = ""
    mysql_runtime: RemoteSyncConfig | None = None


class _ResultProcessingStopped(BaseException):
    def __init__(self, cause: BaseException) -> None:
        self.cause = cause


class LoadExecutor:
    def __init__(self, observe_trial: TrialResultObserver | None = None) -> None:
        self._observe_trial = observe_trial

    async def execute(self, intent: LoadExecutionIntent) -> PersistedRunFactsRef:
        plan = intent.plan
        config = plan.config
        component_graph = build_component_graph(
            config,
            profile_binding=route_profile_binding(plan.route),
            target_api_key=intent.target_api_key,
        )
        for binding in component_graph.plugins("server-diagnostics"):
            result = (plan.diagnostics_probe or {}).get("plugins", {}).get(binding.name)
            if result is not None:
                binding.factory.restore_probe(result)

        ingestion = PersistedFactIngestion(
            ResultDatabase(config.results.database),
            batch_size=config.results.batch_size,
            flush_interval_s=config.results.flush_interval_s,
            queue_size=config.results.queue_size,
        )
        facts = PersistedRunFactsRef(ingestion.database.path, plan.run_id)
        preparation = plan.trial_run.snapshot
        initial_plans = preparation.initial_plans
        scheduling_resolutions = (
            {
                item.trial_id: resolve_scheduling_resolution(item.workload)
                for item in initial_plans
            }
            if initial_plans
            else {
                "adaptive-template": resolve_scheduling_resolution(
                    canonical_execution_workload(config)
                )
            }
        )
        provenance = RunProvenance.build(
            RunProvenanceInputs(
                config,
                plan.prepared,
                component_graph,
                preparation,
                plan.route,
                plan.preparation_bindings,
                scheduling_resolutions,
                plan.diagnostics_probe,
            )
        )
        await run_blocking(
            ingestion.begin_run,
            plan.run_id,
            effective_config=config.model_dump(mode="json"),
            manifest=provenance.persistence_facts(),
        )

        client = None
        try:
            fallback_limits = tuple(
                int(value)
                for value in (
                    getattr(item.workload, "max_in_flight_requests", None)
                    or getattr(item.workload, "concurrency", None)
                    for item in initial_plans
                )
                if value not in (None, "unlimited")
            )
            client = build_protocol_client(
                config.target,
                timeout_s=config.target.protocol.timeout_s,
                max_connections=preparation.max_in_flight_requests
                or max(fallback_limits, default=0),
                protocol=component_graph.plugin("protocol-client"),
                middlewares=tuple(
                    item.factory for item in component_graph.plugins("request-middleware")
                ),
                api_key=intent.target_api_key,
            )
            phase_executor = TrialPhaseExecutor(
                run_id=plan.run_id,
                config=config,
                ingestion=ingestion,
                client=client,
                component_graph=component_graph,
                scheduling_resolutions=scheduling_resolutions,
                server_diagnostics=tuple(
                    item.factory for item in component_graph.plugins("server-diagnostics")
                ),
            )

            while (entry := await run_blocking(plan.trial_run.next_entry)) is not None:
                trial = await phase_executor.execute(entry.plan, entry.selection)
                complete = await run_blocking(
                    _trial_facts_complete, ingestion.database, trial.trial_id
                )
                if complete and self._observe_trial is not None:
                    try:
                        observation = await self._observe_trial(facts, trial.trial_id)
                    except BaseException as error:
                        raise _ResultProcessingStopped(error) from error
                    await run_blocking(plan.trial_run.record, entry, observation)

            await run_blocking(complete_run_facts, ingestion.database, plan.run_id)
        except BaseException as error:
            if isinstance(error, _ResultProcessingStopped):
                error = error.cause
            await run_blocking(
                ingestion.interrupt_run,
                plan.run_id,
                _redacted_runtime_error(
                    error,
                    intent.target_api_key,
                    intent.mysql_runtime,
                ),
            )
            raise error.with_traceback(error.__traceback__) from None
        finally:
            if client is not None:
                await client.close()
        return facts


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


def _trial_facts_complete(database: ResultDatabase, trial_id: str) -> bool:
    with database.connect() as connection:
        row = connection.execute(
            "SELECT status = 'completed' FROM trials WHERE trial_id=?", (trial_id,)
        ).fetchone()
    return bool(row and row[0])


__all__ = ["LoadExecutionIntent", "LoadExecutor", "TrialResultObserver"]
