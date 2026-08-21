from __future__ import annotations

from dataclasses import replace

from perf_benchmark.application.assembly import ComponentGraph, ResolvedSlot, RunSnapshot
from perf_benchmark.application.canonical_protocol import validate_protocol_capabilities
from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    ARRIVAL_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    ERROR_POLICIES,
    READY_SELECTION_POLICIES,
    THINK_TIME_POLICIES,
)
from perf_benchmark.application.trial_assembly import (
    TRIAL_PLANNERS,
    WARMUP_PLANNERS,
    canonical_execution_workload,
    resolve_warmup_config,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.application.server_diagnostics import (
    SERVER_DIAGNOSTICS,
    configured_server_diagnostics_bindings,
)
from perf_benchmark.engine.observers import (
    RESPONSE_OBSERVERS,
    configured_response_observer_bindings,
)
from perf_benchmark.protocols.http import (
    REQUEST_MIDDLEWARES,
    configured_request_middleware_bindings,
)
from perf_benchmark.protocols.plugins import PROTOCOLS, protocol_binding
from perf_benchmark.results.post_run import (
    REPORTERS,
    RESULT_SINKS,
    configured_reporter_bindings,
    configured_result_sink_bindings,
)
from perf_benchmark.results.reports import EXPORTERS, configured_exporter_bindings

_PLUGIN_REGISTRIES = (
    TRIAL_PLANNERS,
    WARMUP_PLANNERS,
    ARRIVAL_POLICIES,
    THINK_TIME_POLICIES,
    CONTEXT_POLICIES,
    ADMISSION_POLICIES,
    READY_SELECTION_POLICIES,
    ERROR_POLICIES,
    CONTROLLERS,
    PROTOCOLS,
    REQUEST_MIDDLEWARES,
    RESPONSE_OBSERVERS,
    RESULT_SINKS,
    REPORTERS,
    EXPORTERS,
    SERVER_DIAGNOSTICS,
)

_SLOT_CARDINALITY = {
    "trial-planner": (1, 1),
    "warmup-planner": (1, 1),
    "workload-controller": (1, 1),
    "arrival-policy": (1, 1),
    "admission-policy": (1, 1),
    "ready-selection-policy": (1, 1),
    "think-time-policy": (1, 1),
    "context-policy": (1, 1),
    "error-policy": (1, 1),
    "protocol-client": (1, 1),
    "request-middleware": (0, None),
    "response-observer": (0, None),
    "reporter": (0, None),
    "exporter": (0, None),
    "result-sink": (0, None),
    "server-diagnostics": (0, None),
}


def build_component_graph(
    config, *, profile_binding, input_kind: CanonicalInputKind
) -> ComponentGraph:
    from perf_benchmark.application.scheduling import resolve_scheduling_resolution

    freeze_plugin_registries()
    profile = None if profile_binding is None else profile_binding.definition
    if (profile is None) != (config.dataset.profile is None) or (
        profile is not None and profile.name != config.dataset.profile
    ):
        raise ValueError("resolved Profile binding does not match dataset.profile")
    workload = canonical_execution_workload(config)
    controller = CONTROLLERS.resolve(workload.kind)
    unit_kind = getattr(controller.factory, "unit_kind", None)
    canonical_unit_kind = "session" if unit_kind == "conversation" else unit_kind
    if profile is not None and canonical_unit_kind not in profile.capabilities.unit_kinds:
        raise ValueError(
            f"workload {workload.kind!r} requires {unit_kind!r} units, but "
            f"dataset Profile {profile.name!r} supports {profile.capabilities.unit_kinds!r}"
        )
    protocol = PROTOCOLS.resolve(config.target.protocol.kind)
    validate_protocol_capabilities(input_kind, protocol.name, protocol.capabilities)
    if config.target.protocol.stream and protocol.capabilities.get("streaming") == "unsupported":
        raise ValueError(f"protocol {protocol.name!r} does not support streaming responses")
    cancellation = config.cancel
    if cancellation is not None:
        if cancellation.chunk is not None and not config.target.protocol.stream:
            raise ValueError(
                "cancel.chunk requires a streaming protocol; non-streaming requests support cancel.time only"
            )
        if cancellation.chunk is not None and protocol.capabilities.get("output_chunks") is not True:
            raise ValueError(
                f"protocol {protocol.name!r} does not provide standard Output Chunk events"
            )
    middleware_bindings = configured_request_middleware_bindings(
        config.target,
        dict(protocol.factory.target_overrides).get("request_id_header"),
    )

    bindings = []
    trial_config = config.trials
    warmup_config = resolve_warmup_config(workload, config.warmup)
    bindings.extend(
        (
            TRIAL_PLANNERS.binding(
                trial_config.kind,
                config=trial_config.model_dump(mode="json", exclude={"kind"}),
            ),
            WARMUP_PLANNERS.binding(
                warmup_config.kind,
                config=warmup_config.model_dump(mode="json", exclude={"kind"}),
            ),
        )
    )
    scheduling_resolution = resolve_scheduling_resolution(workload)
    bindings.extend(
        (
            *scheduling_resolution.bindings,
            protocol_binding(config.target),
            *middleware_bindings,
            *configured_response_observer_bindings(config.target),
            *configured_server_diagnostics_bindings(config.target),
            *configured_reporter_bindings(config.results.reporters),
            *configured_exporter_bindings(config.results.exporters),
            *configured_result_sink_bindings(config.results.sinks),
        )
    )
    frozen_bindings = tuple(replace(binding, order=order) for order, binding in enumerate(bindings))
    slots = tuple(
        ResolvedSlot(name, (name,), minimum, maximum)
        for name, (minimum, maximum) in _SLOT_CARDINALITY.items()
    )
    return ComponentGraph(frozen_bindings, slots)


def create_run_snapshot(
    config, *, profile_binding, input_kind: CanonicalInputKind, graph_builder=None
) -> RunSnapshot:
    """Resolve and freeze the complete execution graph before Run I/O starts."""
    graph = (build_component_graph if graph_builder is None else graph_builder)(
        config,
        profile_binding=profile_binding,
        input_kind=input_kind,
    )
    profile = None
    if profile_binding is not None:
        definition = profile_binding.definition
        profile = {
            "name": definition.name,
            "version": definition.version,
            "contract": profile_binding.contract_version,
            "settings": dict(profile_binding.settings),
        }
    configuration = config.model_dump(mode="json")
    # Direct EffectiveConfig construction is a private Chassis seam used by
    # internal callers. Canonicalize it into the same immutable Plugin Set
    # representation before execution; public Definitions always arrive with
    # this provenance attached by compile_definition().
    identity = {
        "profile": profile,
        "configuration": configuration,
        "component_graph": graph.manifest(),
        "plugin_set": list(tuple(config.plugin_set) or tuple(graph.manifest())),
        "contract_bindings": list(config.contract_bindings),
    }
    return RunSnapshot(
        profile=profile,
        configuration=configuration,
        component_graph=graph,
        graph_hash=graph.manifest_hash(),
        snapshot_hash=canonical_hash(identity),
        plugin_set=tuple(config.plugin_set) or tuple(graph.manifest()),
        contract_bindings=tuple(config.contract_bindings),
    )


def load_builtin_plugins() -> None:
    if missing := [registry.category for registry in _PLUGIN_REGISTRIES if not registry.names()]:
        raise RuntimeError(f"builtin plugin categories are empty: {missing}")


def freeze_plugin_registries() -> None:
    load_builtin_plugins()
    for registry in _PLUGIN_REGISTRIES:
        registry.freeze()
