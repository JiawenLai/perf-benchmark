"""Async Load Execution boundary over one frozen Execution Plan."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
from typing import Awaitable, Callable

from perf_benchmark.application.async_runtime import run_blocking
from perf_benchmark.application.phase_execution import TrialPhaseExecutor
from perf_benchmark.application.scheduling import resolve_scheduling_resolution
from perf_benchmark.application.tuner import TrialObservation
from perf_benchmark.application.workload_preparer import ExecutionPlan
from perf_benchmark.config import RemoteSyncConfig
from perf_benchmark.protocols.plugins import build_protocol_client
from perf_benchmark.results.ingestion import PersistedFactIngestion
from perf_benchmark.results.result_projection import PersistedRunFactsRef
from perf_benchmark.results.run_projection import complete_run_facts
from perf_benchmark.results.schema import ResultDatabase
from perf_benchmark.results.facts import RunArtifactFacts, RunArtifactKind, RunFacts
from perf_benchmark.results.facts import RunProvenance
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.core.errors import BenchmarkError, ConfigurationError, ProtocolError
from perf_benchmark.protocols.api_keys import ApiKeySelector


TrialResultObserver = Callable[[PersistedRunFactsRef, str], Awaitable[TrialObservation]]


@dataclass(frozen=True, slots=True)
class LoadExecutionIntent:
    plan: ExecutionPlan
    target_api_key: str = ""
    mysql_runtime: RemoteSyncConfig | None = None
    target_api_keys: tuple[str, ...] = ()
    api_key_selector: ApiKeySelector | None = None


class _ResultProcessingStopped(BaseException):
    def __init__(self, cause: BaseException) -> None:
        self.cause = cause


class LoadExecutor:
    def __init__(self, observe_trial: TrialResultObserver | None = None) -> None:
        self._observe_trial = observe_trial

    async def execute(self, intent: LoadExecutionIntent) -> PersistedRunFactsRef:
        plan = intent.plan
        config = plan.config
        component_graph = plan.component_graph
        runtime_diagnostics = tuple(
            binding.factory.with_api_key(intent.target_api_key)
            for binding in component_graph.plugins("server-diagnostics")
        )
        for binding, collector in zip(
            component_graph.plugins("server-diagnostics"), runtime_diagnostics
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
        facts = PersistedRunFactsRef(ingestion.database.path, plan.run_id)
        preparation = plan.trial_run.snapshot
        initial_plans = preparation.initial_plans
        scheduling_resolutions = dict(plan.scheduling_resolutions)
        plugin_set = plan.run_snapshot.plugin_set or tuple(component_graph.manifest())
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
                        if config.cancel is None
                        else config.cancel.model_dump(mode="json")
                    ),
                    retry_policy=(
                        None
                        if config.retry is None
                        else config.retry.model_dump(mode="json")
                    ),
                    graph_hash=plugin_graph_hash,
                    profile_identity=(
                        None
                        if plan.run_snapshot.profile is None
                        else canonical_hash(dict(plan.run_snapshot.profile))
                    ),
                    data_fingerprint=plan.prepared_dataset_identity,
                    protocol_fingerprint=canonical_hash({"plugins": [dict(item) for item in protocol_plugins]}),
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
                api_key_selector=intent.api_key_selector,
            )
            phase_executor = TrialPhaseExecutor(
                run_id=plan.run_id,
                config=config,
                ingestion=ingestion,
                client=client,
                component_graph=component_graph,
                scheduling_resolutions=scheduling_resolutions,
                resolve_scheduling=partial(
                    resolve_scheduling_resolution,
                    binding=partial(_frozen_binding, component_graph),
                ),
                server_diagnostics=runtime_diagnostics,
            )

            while (entry := await run_blocking(plan.next_trial)) is not None:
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
                    intent.target_api_keys,
                ),
                termination_kind=_termination_kind(error),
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


def _frozen_binding(graph, registry, name, config, order=None):
    binding = graph.plugin(registry.category)
    if binding.name != name:
        raise ValueError(f"frozen graph binds {registry.category}={binding.name!r}, not {name!r}")
    return replace(binding, config=config)


__all__ = ["LoadExecutionIntent", "LoadExecutor", "TrialResultObserver"]
