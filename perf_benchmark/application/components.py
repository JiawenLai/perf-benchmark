from __future__ import annotations

from dataclasses import replace

from perf_benchmark.application.assembly import PluginGraph, ResolvedSlot, RunSnapshot
from perf_benchmark.application.canonical_protocol import validate_protocol_capabilities
from perf_benchmark.application.controllers import (
    COMPONENT_REGISTRIES,
)
from perf_benchmark.application.trial_assembly import (
    TRIAL_PLANNERS,
    WARMUP_PLANNERS,
    canonical_execution_workload,
)
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.plugin_contracts import ClientHealthContract, HostTelemetryContract
from perf_benchmark.application.server_diagnostics import (
    SERVER_DIAGNOSTICS,
    configured_target_diagnostics_bindings,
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
    PROTOCOLS,
    REQUEST_MIDDLEWARES,
    RESPONSE_OBSERVERS,
    RESULT_SINKS,
    REPORTERS,
    EXPORTERS,
    SERVER_DIAGNOSTICS,
)

_COMPONENT_REGISTRIES = (
    TRIAL_PLANNERS,
    WARMUP_PLANNERS,
    *COMPONENT_REGISTRIES,
)

_SLOT_CARDINALITY = {
    "workload": (1, 1),
    "protocol-client": (1, 1),
    "request-middleware": (0, None),
    "response-observer": (0, None),
    "reporter": (0, None),
    "exporter": (0, None),
    "result-sink": (0, None),
    "client-health": (1, 1),
    "target-diagnostics": (0, None),
    "host-telemetry": (1, 1),
}


def build_plugin_graph(
    config, *, profile_binding, input_kind: CanonicalInputKind
) -> PluginGraph:
    freeze_plugin_registries()
    profile = None if profile_binding is None else profile_binding.definition
    if (profile is None) != (config.dataset.profile is None) or (
        profile is not None and profile.name != config.dataset.profile
    ):
        raise ValueError("resolved Profile binding does not match dataset.profile")
    workload = canonical_execution_workload(config)
    unit_kind = "conversation" if workload.kind in {
        "fixed-active-sessions",
        "session-request-rate",
    } else "independent"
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
    bindings.extend(
        (
            _workload_binding(config, workload),
            protocol_binding(config.target),
            *middleware_bindings,
            *configured_response_observer_bindings(config.target),
            PluginBinding(
                "client-health",
                "chassis/client-health",
                "1",
                config=config.quality.client_health.model_dump(mode="json"),
                capabilities={"authority": "diagnostic", "lifecycle": "trial"},
                criticality="best-effort",
                factory=ClientHealthContract(
                    config.quality.client_health.model_dump(mode="json")
                ),
            ),
            *configured_target_diagnostics_bindings(config.target),
            PluginBinding(
                "host-telemetry",
                "chassis/system-telemetry",
                "1",
                config={"sampling": "bounded-trial-window"},
                capabilities={"authority": "diagnostic", "lifecycle": "trial"},
                criticality="best-effort",
                factory=HostTelemetryContract("system", "bounded-trial-window"),
            ),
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
    return PluginGraph(frozen_bindings, slots)


def create_run_snapshot(
    config, *, profile_binding, input_kind: CanonicalInputKind, graph_builder=None
) -> RunSnapshot:
    """Resolve and freeze the complete execution graph before Run I/O starts."""
    graph = (build_plugin_graph if graph_builder is None else graph_builder)(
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
    configuration = sanitize_persisted(config.model_dump(mode="json"))
    plugin_set = tuple(sanitize_persisted(item) for item in config.plugin_set)
    identity = {
        "profile": profile,
        "configuration": configuration,
        "plugin_graph": graph.manifest(),
        "plugin_set": list(plugin_set),
        "contract_bindings": list(config.contract_bindings),
    }
    return RunSnapshot(
        profile=profile,
        configuration=configuration,
        plugin_graph=graph,
        graph_hash=graph.manifest_hash(),
        snapshot_hash=canonical_hash(identity),
        plugin_set=plugin_set,
        contract_bindings=config.contract_bindings,
    )


def load_builtin_plugins() -> None:
    if missing := [registry.category for registry in (*_PLUGIN_REGISTRIES, *_COMPONENT_REGISTRIES) if not registry.names()]:
        raise RuntimeError(f"builtin plugin categories are empty: {missing}")


def freeze_plugin_registries() -> None:
    load_builtin_plugins()
    for registry in (*_PLUGIN_REGISTRIES, *_COMPONENT_REGISTRIES):
        registry.freeze()


def _workload_binding(config, workload):
    """Resolve one public Workload binding; its internal policies stay private."""
    compilation = getattr(config, "_workload_compilation", None)
    if compilation is None:
        from perf_benchmark.plugin_contracts import (
            WorkloadCompilation,
            private_component_manifest,
        )

        trials = config.trials
        compilation = WorkloadCompilation(
            workload=workload,
            trials=trials,
            warmup=config.warmup,
            cancel=config.cancel,
            retry=config.retry,
            component_manifest=private_component_manifest(workload, trials, config.warmup),
        )
    activation = next(
        (
            item
            for item in config.plugin_set
            if "workload" in item.get("provides", ())
        ),
        None,
    )
    if activation is None:
        raise ValueError("Workload Activation is required before Run assembly")
    return PluginBinding(
        "workload",
        str(activation["plugin"]),
        str(activation["version"]),
        config=compilation.identity,
        criticality=str(activation.get("criticality", "required")),
    )
