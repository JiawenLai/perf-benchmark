"""Async Load Execution boundary over one frozen Execution Plan."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Awaitable, Callable

from perf_benchmark.application.run.async_runtime import run_blocking
from perf_benchmark.application.execution.phase_execution import TrialPhaseExecutor
from perf_benchmark.application.execution.tuner import TrialObservation
from perf_benchmark.application.preparation.workload_preparer import ExecutionPlan
from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.result_projection import PersistedRunFactsRef
from perf_benchmark.results.run_projection import complete_run_facts
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.facts import RunArtifactFacts, RunArtifactKind, RunFacts
from perf_benchmark.results.facts import RunProvenance
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.core.errors import BenchmarkError, ConfigurationError, ProtocolError
from perf_benchmark.protocols.api_keys import ApiKeySelector
from perf_benchmark.application.observability.telemetry import (
    SystemTelemetrySampler,
    TelemetryCollector,
)
from perf_benchmark.application.observability.observation_bindings import telemetry_sinks_from_bindings
from perf_benchmark.application.observability.observation_exposition import ObservationExposition

_LOG = logging.getLogger(__name__)


TrialResultObserver = Callable[[PersistedRunFactsRef, str], Awaitable[TrialObservation]]


@dataclass(frozen=True, slots=True)
class LoadExecutionIntent:
    plan: ExecutionPlan
    target_api_key: str = ""
    mysql_runtime: RemoteSyncConfig | None = None
    target_api_keys: tuple[str, ...] = ()
    api_key_selector: ApiKeySelector | None = None
    exposition: ObservationExposition | None = None


class _ResultProcessingStopped(BaseException):
    def __init__(self, cause: BaseException) -> None:
        self.cause = cause


class LoadExecutor:
    def __init__(self, observe_trial: TrialResultObserver | None = None) -> None:
        self._observe_trial = observe_trial

    async def execute(self, intent: LoadExecutionIntent) -> PersistedRunFactsRef:
        plan = intent.plan
        config = plan.config
        compilation = plan.workload_compilation
        plugin_graph = plan.plugin_graph
        _LOG.info(
            "load_execution_begin run_id=%s planned_trials=%d protocol=%s "
            "observation_sinks=%d",
            plan.run_id,
            len(plan.trial_run.snapshot.initial_plans),
            plugin_graph.plugin("protocol").plugin,
            len(plugin_graph.plugins("telemetry")),
        )
        runtime_diagnostics = tuple(
            binding.provider.with_api_key(intent.target_api_key)
            for binding in plugin_graph.plugins("target-diagnostics")
        )
        for binding, collector in zip(
            plugin_graph.plugins("target-diagnostics"), runtime_diagnostics
        ):
            result = (plan.diagnostics_probe or {}).get("plugins", {}).get(binding.name)
            if result is not None:
                collector.restore_probe(result)

        ingestion = PersistedFactIngestion(
            ResultDatabase(config.results.database),
            batch_size=config.results.batch_size,
            flush_interval_s=config.results.flush_interval_s,
            queue_size=config.results.queue_size,
        )
        _LOG.debug(
            "fact_store_open database=%s run_id=%s",
            config.results.database,
            plan.run_id,
        )
        facts = PersistedRunFactsRef(ingestion.database.path, plan.run_id)
        preparation = plan.trial_run.snapshot
        initial_plans = preparation.initial_plans
        scheduling_resolutions = dict(plan.scheduling_resolutions)
        plugin_set = plan.run_snapshot.plugin_set or tuple(plugin_graph.manifest())
        contract_bindings = plan.run_snapshot.contract_bindings
        plugin_graph_hash = canonical_hash(
            {
                "plugins": [dict(item) for item in plugin_set],
                "contracts": [dict(item) for item in contract_bindings],
            }
        )
        protocol_plugins = tuple(
            item for item in plugin_set if "protocol" in item.get("provides", ())
        )
        await run_blocking(
            ingestion.begin_run,
            plan.run_id,
            effective_config=config.model_dump(mode="json"),
            run_facts=RunFacts(
                prepared_dataset_identity=plan.prepared_dataset_identity,
                route_facts={
                    "kind": plan.route.kind.value,
                    "output_kind": plan.route.input_kind.value,
                    "bindings": [item.as_dict() for item in plan.preparation_bindings],
                },
                component_graph_hash=plugin_graph_hash,
                provenance=RunProvenance(
                    plugin_bindings=plugin_set,
                    contract_bindings=contract_bindings,
                    cancellation_policy=(
                        None
                        if compilation is None or compilation.cancel is None
                        else compilation.cancel.model_dump(mode="json")
                    ),
                    retry_policy=(
                        None
                        if compilation is None or compilation.retry is None
                        else compilation.retry.model_dump(mode="json")
                    ),
                    graph_hash=plugin_graph_hash,
                    profile_identity=(
                        None
                        if plan.run_snapshot.profile is None
                        else canonical_hash(dict(plan.run_snapshot.profile))
                    ),
                    data_fingerprint=plan.prepared_dataset_identity,
                    protocol_fingerprint=canonical_hash(
                        {"plugins": [dict(item) for item in protocol_plugins]}
                    ),
                    runtime_fingerprint=canonical_hash(
                        {
                            "plugins": [dict(item) for item in plugin_set],
                            "contracts": [dict(item) for item in contract_bindings],
                        }
                    ),
                    global_seed=config.seed,
                ),
                diagnostics=plan.diagnostics_probe or {"status": "not-run"},
                artifacts=(
                    RunArtifactFacts(
                        RunArtifactKind.PREPARED_DATASET,
                        plan.prepared_dataset_identity,
                    ),
                    *(
                        RunArtifactFacts(
                            RunArtifactKind.PREPARED_WORKLOAD,
                            item.prepared_workload.artifact_identity,
                            item.manifest.selected_ids_hash,
                        )
                        for item in preparation.selections
                    ),
                ),
                population=(
                    dict(preparation.selections[0].manifest.population_counts)
                    if preparation.selections
                    else {}
                ),
            ),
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
            client = plugin_graph.plugin("protocol").provider.build_client(
                max_connections=preparation.max_in_flight_requests
                or max(fallback_limits, default=0),
                api_key=intent.target_api_key,
                api_key_selector=intent.api_key_selector,
            )
            catalog_sinks = telemetry_sinks_from_bindings(plugin_graph.bindings)
            owned_exposition = intent.exposition is None
            exposition = intent.exposition or ObservationExposition(
                config.quality.observation_exposition
            )
            if owned_exposition:
                exposition.start()
            try:
                phase_executor = TrialPhaseExecutor(
                    run_id=plan.run_id,
                    config=config,
                    ingestion=ingestion,
                    client=client,
                    plugin_graph=plugin_graph,
                    workload_compilation=plan.workload_compilation,
                    host_telemetry=TelemetryCollector(
                        SystemTelemetrySampler(),
                        catalog_sinks,
                    ),
                    scheduling_resolutions=scheduling_resolutions,
                    server_diagnostics=runtime_diagnostics,
                    exposition=exposition,
                )

                while (entry := await run_blocking(plan.next_trial)) is not None:
                    concurrency = getattr(entry.plan.workload, "concurrency", None)
                    _LOG.info(
                        "load_trial_begin run_id=%s trial_id=%s concurrency=%s",
                        plan.run_id,
                        entry.plan.trial_id,
                        concurrency,
                    )
                    trial = await phase_executor.execute(entry.plan, entry.selection)
                    complete = await run_blocking(
                        _trial_facts_complete, ingestion.database, trial.trial_id
                    )
                    if complete and self._observe_trial is not None:
                        try:
                            observation = await self._observe_trial(facts, trial.trial_id)
                        except BaseException as error:
                            raise _ResultProcessingStopped(error) from error
                        await run_blocking(plan.record_trial, entry, observation)

                await run_blocking(complete_run_facts, ingestion.database, plan.run_id)
                _LOG.info(
                    "load_execution_complete run_id=%s database=%s",
                    plan.run_id,
                    ingestion.database.path,
                )
            finally:
                if owned_exposition:
                    exposition.stop()
        except BaseException as error:
            _LOG.error(
                "load_execution_failed run_id=%s error_type=%s",
                plan.run_id,
                type(error).__name__,
                exc_info=True,
            )
            if isinstance(error, _ResultProcessingStopped):
                error = error.cause
            await run_blocking(
                ingestion.interrupt_run,
                plan.run_id,
                _redacted_runtime_error(
                    error,
                    intent.target_api_key,
                    intent.mysql_runtime,
                    intent.target_api_keys,
                ),
                termination_kind=_termination_kind(error),
            )
            raise error.with_traceback(error.__traceback__) from None
        finally:
            if client is not None:
                _LOG.debug("protocol_client_close_begin run_id=%s", plan.run_id)
                await client.close()
                _LOG.debug("protocol_client_close_complete run_id=%s", plan.run_id)
        return facts


def _redacted_runtime_error(
    error: BaseException,
    target_api_key: str,
    mysql_runtime: RemoteSyncConfig | None,
    target_api_keys: tuple[str, ...] = (),
) -> RuntimeError:
    message = str(error)
    values = [target_api_key, *target_api_keys]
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


def _termination_kind(error: BaseException) -> str:
    if isinstance(error, ConfigurationError) or (
        isinstance(error, BenchmarkError) and error.stage in {"configuration", "preparation"}
    ):
        return "configuration_failure"
    if isinstance(error, ProtocolError) or (
        isinstance(error, BenchmarkError) and error.stage in {"protocol", "target"}
    ):
        return "target_failure"
    return "tool_crash"


__all__ = ["LoadExecutionIntent", "LoadExecutor", "TrialResultObserver"]
