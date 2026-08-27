from __future__ import annotations

from dataclasses import replace

from perf_benchmark.application.assembly import PluginGraph, ResolvedSlot, RunSnapshot
from perf_benchmark.application.canonical_protocol import validate_protocol_capabilities
from perf_benchmark.application.trial_assembly import canonical_execution_workload
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.plugins.catalog import PluginActivation
from perf_benchmark.plugins.contracts import ClientHealthContract, HostTelemetryContract
from perf_benchmark.application.server_diagnostics import configured_target_diagnostics_bindings
from perf_benchmark.results.post_run import (
    configured_reporter_bindings,
    configured_result_sink_bindings,
)
from perf_benchmark.results.reports import configured_exporter_bindings
from perf_benchmark.application.observation_bindings import (
    configured_analyzer_bindings,
    configured_telemetry_bindings,
)

# Contract cardinality for public Host Contracts only (workload / protocol /
# delivery / observation). Private workload policies are not Slot providers.
_SLOT_CARDINALITY = {
    "workload": (1, 1),
    "protocol": (1, 1),
    "reporter": (0, None),
    "exporter": (0, None),
    "result-sink": (0, None),
    "telemetry": (0, None),
    "analyzer": (0, None),
    "client-health": (1, 1),
    "target-diagnostics": (0, None),
    "host-telemetry": (1, 1),
}


def build_plugin_graph(config, *, profile_binding, input_kind: CanonicalInputKind) -> PluginGraph:
    profile = None if profile_binding is None else profile_binding.definition
    if (profile is None) != (config.dataset.profile is None) or (
        profile is not None and profile.name != config.dataset.profile
    ):
        raise ValueError("resolved Profile binding does not match dataset.profile")
    workload = canonical_execution_workload(config)
    unit_kind = (
        "conversation"
        if workload.kind
        in {
            "fixed-active-sessions",
            "session-request-rate",
        }
        else "independent"
    )
    canonical_unit_kind = "session" if unit_kind == "conversation" else unit_kind
    if profile is not None and canonical_unit_kind not in profile.capabilities.unit_kinds:
        raise ValueError(
            f"workload {workload.kind!r} requires {unit_kind!r} units, but "
            f"dataset Profile {profile.name!r} supports {profile.capabilities.unit_kinds!r}"
        )
    protocol = _protocol_provider(config)
    protocol_name = _protocol_activation(config)["plugin"]
    validate_protocol_capabilities(input_kind, protocol_name, protocol.capabilities)
    if config.target.protocol.stream and protocol.capabilities.get("streaming") == "unsupported":
        raise ValueError(f"protocol {protocol_name!r} does not support streaming responses")
    cancellation = config.cancel
    if cancellation is not None:
        if cancellation.chunk is not None and not config.target.protocol.stream:
            raise ValueError(
                "cancel.chunk requires a streaming protocol; non-streaming requests support cancel.time only"
            )
        if (
            cancellation.chunk is not None
            and protocol.capabilities.get("output_chunks") is not True
        ):
            raise ValueError(
                f"protocol {protocol_name!r} does not provide standard Output Chunk events"
            )
    bindings = []
    bindings.extend(
        (
            _workload_binding(config, workload),
            _protocol_binding(config, protocol),
            PluginActivation(
                name="chassis/client-health",
                plugin="chassis/client-health",
                version="1",
                scope="execution",
                config=config.quality.client_health.model_dump(mode="json"),
                criticality="best-effort",
                provides=("client-health",),
                manifest={"capabilities": {"authority": "diagnostic", "lifecycle": "trial"}},
                factory=ClientHealthContract(config.quality.client_health.model_dump(mode="json")),
            ),
            *configured_target_diagnostics_bindings(config.target),
            PluginActivation(
                name="chassis/system-telemetry",
                plugin="chassis/system-telemetry",
                version="1",
                scope="execution",
                config={"sampling": "bounded-trial-window"},
                criticality="best-effort",
                provides=("host-telemetry",),
                manifest={"capabilities": {"authority": "diagnostic", "lifecycle": "trial"}},
                factory=HostTelemetryContract("system", "bounded-trial-window"),
            ),
            *configured_reporter_bindings(config, getattr(config, "_reporter_activations", None)),
            *configured_exporter_bindings(config, getattr(config, "_exporter_activations", None)),
            *configured_result_sink_bindings(config, getattr(config, "_sink_activations", None)),
            *configured_telemetry_bindings(config, getattr(config, "_telemetry_activations", None)),
            *configured_analyzer_bindings(config, getattr(config, "_analyzer_activations", None)),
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


def _workload_binding(config, workload):
    """Resolve one public Workload binding; its internal policies stay private."""
    compilation = getattr(config, "_workload_compilation", None)
    if compilation is None:
        raise ValueError("WorkloadCompilation is required before graph assembly")
    activation = next(
        (item for item in config.plugin_set if "workload" in item.get("provides", ())),
        None,
    )
    if activation is None:
        raise ValueError("Workload Activation is required before Run assembly")
    return PluginActivation(
        name=str(activation["plugin"]),
        plugin=str(activation["plugin"]),
        version=str(activation["version"]),
        scope="execution",
        config=compilation.identity,
        criticality=str(activation.get("criticality", "required")),
        provides=("workload",),
    )


def _protocol_activation(config):
    activation = next(
        (item for item in config.plugin_set if "protocol" in item.get("provides", ())), None
    )
    if activation is None:
        raise ValueError("Protocol Activation is required before Run assembly")
    return activation


def _protocol_provider(config):
    provider = getattr(config, "_protocol_provider", None)
    if provider is None:
        raise ValueError("ProtocolProvider is required before Run assembly")
    return provider


def _protocol_binding(config, provider) -> PluginActivation:
    activation = _protocol_activation(config)
    return PluginActivation(
        name=str(activation["name"]),
        plugin=str(activation["plugin"]),
        version=str(activation["version"]),
        scope="run",
        config=activation["config"],
        criticality=str(activation.get("criticality", "required")),
        provides=("protocol",),
        manifest={**activation["manifest"], "capabilities": dict(provider.capabilities)},
        factory=provider,
    )
