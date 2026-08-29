# Run-start Plugin resolution and frozen PluginGraph assembly.

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.freeze import copy_value
from perf_benchmark.application.preparation.canonical_protocol import validate_protocol_capabilities
from perf_benchmark.application.preparation.trial_assembly import canonical_execution_workload
from perf_benchmark.corpus import InputKind
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.plugins.host.registry import PluginInstance
from perf_benchmark.plugins.host.contracts import ClientHealthContract, HostTelemetryContract
from perf_benchmark.application.observability.server_diagnostics import configured_target_diagnostics_bindings
from perf_benchmark.results.post_run import (
    configured_reporter_bindings,
    configured_result_sink_bindings,
)
from perf_benchmark.results.reports import configured_exporter_bindings
from perf_benchmark.application.observability.observation_bindings import (
    configured_analyzer_bindings,
    configured_telemetry_bindings,
)

_LOG = logging.getLogger(__name__)


def _validate_binding_count(
    *, slot_name: str, minimum: int, maximum: int | None, count: int
) -> None:
    if count < minimum:
        raise ValueError(f"Slot {slot_name!r} requires at least {minimum} binding(s), got {count}")
    if maximum is not None and count > maximum:
        raise ValueError(f"Slot {slot_name!r} allows at most {maximum} binding(s), got {count}")


@dataclass(frozen=True, slots=True)
class ResolvedSlot:
    # Registry-free Slot contract retained by a resolved Run graph.

    name: str
    config_path: tuple[str, ...]
    minimum: int
    maximum: int | None

    def validate_count(self, count: int) -> None:
        _validate_binding_count(
            slot_name=self.name,
            minimum=self.minimum,
            maximum=self.maximum,
            count=count,
        )


@dataclass(frozen=True, slots=True)
class PluginGraph:
    # All resolved Plugin instances for one Run, validated and deeply frozen.

    instances: tuple[PluginInstance, ...]
    slots: tuple[ResolvedSlot, ...] = ()
    _slots_by_name: Mapping[str, ResolvedSlot] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.slots:
            categories = tuple(dict.fromkeys(plugin.kind for plugin in self.instances))
            inferred = tuple(
                ResolvedSlot(
                    category,
                    (category,),
                    sum(plugin.kind == category for plugin in self.instances),
                    sum(plugin.kind == category for plugin in self.instances),
                )
                for category in categories
            )
            object.__setattr__(self, "slots", inferred)
        definitions = {slot.name: slot for slot in self.slots}
        if len(definitions) != len(self.slots):
            raise ValueError("PluginGraph Slot names must be unique")
        unknown = {plugin.kind for plugin in self.instances}.difference(definitions)
        if unknown:
            raise ValueError(f"PluginGraph contains unknown Slot bindings: {sorted(unknown)!r}")
        orders = tuple(plugin.order for plugin in self.instances)
        if orders != tuple(range(len(self.instances))):
            raise ValueError("PluginGraph instance order must be contiguous from zero")
        for slot in self.slots:
            slot.validate_count(sum(plugin.kind == slot.name for plugin in self.instances))
        object.__setattr__(self, "_slots_by_name", MappingProxyType(definitions))

    def plugins(self, slot_name: str) -> tuple[PluginInstance, ...]:
        if slot_name not in self._slots_by_name:
            raise ValueError(f"unknown Slot {slot_name!r}")
        return tuple(plugin for plugin in self.instances if plugin.kind == slot_name)

    def plugin(self, slot_name: str) -> PluginInstance:
        bindings = self.plugins(slot_name)
        if len(bindings) != 1:
            raise ValueError(
                f"Slot {slot_name!r} requires exactly one resolved binding, got {len(bindings)}"
            )
        return bindings[0]

    def with_slot_plugins(
        self,
        replacements: Mapping[str, Sequence[PluginInstance]],
    ) -> "PluginGraph":
        # Return a graph view with selected Slot bindings replaced.
        replacement_categories = set(replacements)
        unknown = replacement_categories.difference(self._slots_by_name)
        if unknown:
            raise ValueError(f"unknown replacement Slot(s): {sorted(unknown)!r}")
        merged = [
            plugin for plugin in self.instances if plugin.kind not in replacement_categories
        ]
        for category, bindings in replacements.items():
            merged.extend(bindings)
        frozen = tuple(binding.with_order(index) for index, binding in enumerate(merged))
        return PluginGraph(frozen, self.slots)

    def manifest(self) -> list[dict[str, object]]:
        manifest = []
        for binding in self.instances:
            manifest.append(
                {
                    "slot": binding.kind,
                    "plugin": binding.name,
                    "version": binding.version,
                    "config": sanitize_persisted(copy_value(binding.config, frozen=False)),
                    "capabilities": copy_value(binding.capabilities, frozen=False),
                    "order": binding.order,
                    "criticality": binding.criticality,
                }
            )
        return manifest

    def manifest_hash(self) -> str:
        return hashlib.sha256(
            json.dumps(
                self.manifest(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class RunSnapshot:
    """Immutable Run-start identity and resolved execution graph.

    The snapshot is deliberately registry-free: a running Run retains the
    resolved bindings and normalized configuration even if the control plane
    later installs or configures another plugin.
    """

    profile: Mapping[str, object] | None
    configuration: Mapping[str, object]
    plugin_graph: PluginGraph
    graph_hash: str
    snapshot_hash: str
    plugin_set: tuple[Mapping[str, object], ...] = ()

    def __post_init__(self) -> None:
        if not self.graph_hash or not self.snapshot_hash:
            raise ValueError("Run Snapshot identities must not be empty")
        object.__setattr__(self, "profile", copy_value(self.profile, frozen=True))
        object.__setattr__(self, "configuration", copy_value(self.configuration, frozen=True))
        object.__setattr__(
            self, "plugin_set", tuple(copy_value(item, frozen=True) for item in self.plugin_set)
        )

    @property
    def manifest(self) -> tuple[Mapping[str, object], ...]:
        return tuple(copy_value(item, frozen=True) for item in self.plugin_graph.manifest())

    def with_configuration(self, configuration: Mapping[str, object]) -> "RunSnapshot":
        """Finalize identity after non-plugin resources are resolved."""
        configuration = sanitize_persisted(configuration)
        identity = {
            "profile": copy_value(self.profile, frozen=False),
            "configuration": copy_value(configuration, frozen=False),
            "plugin_graph": self.plugin_graph.manifest(),
            "plugin_set": [copy_value(item, frozen=False) for item in self.plugin_set],
        }
        return RunSnapshot(
            profile=self.profile,
            configuration=configuration,
            plugin_graph=self.plugin_graph,
            graph_hash=self.graph_hash,
            snapshot_hash=canonical_hash(identity),
            plugin_set=self.plugin_set,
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


def build_plugin_graph(config, *, profile_binding, input_kind: InputKind) -> PluginGraph:
    _LOG.info(
        "plugin_graph_build_begin input_kind=%s dataset_profile=%s configured_plugins=%d",
        input_kind.value,
        config.dataset.profile,
        len(config.plugin_set),
    )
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
    protocol_name = _configured_plugin(config, "protocol")["plugin"]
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
            PluginInstance.builtin(
                name="chassis/client-health",
                plugin="chassis/client-health",
                kind="client-health",
                provider=ClientHealthContract(config.quality.client_health.model_dump(mode="json")),
                config=config.quality.client_health.model_dump(mode="json"),
                criticality="best-effort",
                capabilities={"authority": "diagnostic", "lifecycle": "trial"},
            ),
            *configured_target_diagnostics_bindings(config.target),
            PluginInstance.builtin(
                name="chassis/system-telemetry",
                plugin="chassis/system-telemetry",
                kind="host-telemetry",
                provider=HostTelemetryContract("system", "bounded-trial-window"),
                config={"sampling": "bounded-trial-window"},
                criticality="best-effort",
                capabilities={"authority": "diagnostic", "lifecycle": "trial"},
            ),
            *configured_reporter_bindings(config, getattr(config, "_reporter_bindings", None)),
            *configured_exporter_bindings(config, getattr(config, "_exporter_bindings", None)),
            *configured_result_sink_bindings(config, getattr(config, "_sink_bindings", None)),
            *configured_telemetry_bindings(config, getattr(config, "_telemetry_bindings", None)),
            *configured_analyzer_bindings(config, getattr(config, "_analyzer_bindings", None)),
        )
    )
    frozen_bindings = tuple(binding.with_order(order) for order, binding in enumerate(bindings))
    slots = tuple(
        ResolvedSlot(name, (name,), minimum, maximum)
        for name, (minimum, maximum) in _SLOT_CARDINALITY.items()
    )
    graph = PluginGraph(frozen_bindings, slots)
    _LOG.info(
        "plugin_graph_build_complete instances=%d graph_hash=%s",
        len(frozen_bindings),
        graph.manifest_hash(),
    )
    return graph


def create_run_snapshot(
    config, *, profile_binding, input_kind: InputKind, graph_builder=None
) -> RunSnapshot:
    """Resolve and freeze the complete execution graph before Run I/O starts."""
    _LOG.info("run_snapshot_create_begin input_kind=%s", input_kind.value)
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
    }
    snapshot = RunSnapshot(
        profile=profile,
        configuration=configuration,
        plugin_graph=graph,
        graph_hash=graph.manifest_hash(),
        snapshot_hash=canonical_hash(identity),
        plugin_set=plugin_set,
    )
    _LOG.info(
        "run_snapshot_create_complete snapshot_hash=%s graph_hash=%s plugins=%d",
        snapshot.snapshot_hash,
        snapshot.graph_hash,
        len(snapshot.plugin_set),
    )
    return snapshot


def _workload_binding(config, workload) -> PluginInstance:
    """Resolve one public Workload binding; its internal policies stay private."""
    compilation = getattr(config, "_workload_compilation", None)
    if compilation is None:
        raise ValueError("WorkloadCompilation is required before graph assembly")
    selected = _configured_plugin(config, "workload")
    return PluginInstance.builtin(
        name=str(selected["name"]),
        plugin=str(selected["plugin"]),
        version=str(selected["version"]),
        kind="workload",
        config=compilation.identity,
        criticality=str(selected.get("criticality", "required")),
        capabilities=selected.get("capabilities", {}),
        provider=compilation,
    )


def _configured_plugin(config, kind: str):
    matches = tuple(item for item in config.plugin_set if item.get("kind") == kind)
    if len(matches) != 1:
        raise ValueError(f"exactly one configured {kind} plugin is required")
    return matches[0]


def _protocol_provider(config):
    provider = getattr(config, "_protocol_provider", None)
    if provider is None:
        raise ValueError("ProtocolProvider is required before Run assembly")
    return provider


def _protocol_binding(config, provider) -> PluginInstance:
    selected = _configured_plugin(config, "protocol")
    return PluginInstance.builtin(
        name=str(selected["name"]),
        plugin=str(selected["plugin"]),
        version=str(selected["version"]),
        kind="protocol",
        config=selected["config"],
        criticality=str(selected.get("criticality", "required")),
        capabilities=dict(provider.capabilities),
        provider=provider,
    )
