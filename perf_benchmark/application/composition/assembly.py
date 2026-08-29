# Run-start Plugin resolution and frozen PluginGraph assembly.

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.freeze import copy_value
from perf_benchmark.application.preparation.canonical_protocol import validate_protocol_capabilities
from perf_benchmark.config.benchmark_definition import BenchmarkCompilation
from perf_benchmark.corpus import InputKind
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.plugins.host.registry import PluginInstance
from perf_benchmark.plugins.host.contracts import ClientHealthContract, HostTelemetryContract
from perf_benchmark.application.observability.server_diagnostics import (
    configured_target_diagnostics_bindings,
)

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PluginGraph:
    # All resolved Plugin instances for one Run, validated and deeply frozen.

    instances: tuple[PluginInstance, ...]

    def __post_init__(self) -> None:
        orders = tuple(plugin.order for plugin in self.instances)
        if orders != tuple(range(len(self.instances))):
            raise ValueError("PluginGraph instance order must be contiguous from zero")
        names = tuple(plugin.name for plugin in self.instances)
        if len(names) != len(set(names)):
            raise ValueError("PluginGraph instance names must be unique")

    def plugins(self, kind: str) -> tuple[PluginInstance, ...]:
        return tuple(plugin for plugin in self.instances if plugin.kind == kind)

    def plugin(self, kind: str) -> PluginInstance:
        bindings = self.plugins(kind)
        if len(bindings) != 1:
            raise ValueError(
                f"plugin kind {kind!r} requires exactly one instance, got {len(bindings)}"
            )
        return bindings[0]

    def with_plugins(
        self,
        replacements: Mapping[str, Sequence[PluginInstance]],
    ) -> "PluginGraph":
        replacement_kinds = set(replacements)
        unknown = replacement_kinds.difference(plugin.kind for plugin in self.instances)
        if unknown:
            raise ValueError(f"unknown replacement plugin kinds: {sorted(unknown)!r}")
        for kind, bindings in replacements.items():
            if any(binding.kind != kind for binding in bindings):
                raise ValueError(f"replacement instances must use plugin kind {kind!r}")
        merged = [plugin for plugin in self.instances if plugin.kind not in replacement_kinds]
        for bindings in replacements.values():
            merged.extend(bindings)
        frozen = tuple(binding.with_order(index) for index, binding in enumerate(merged))
        return PluginGraph(frozen)

    def manifest(self) -> list[dict[str, object]]:
        manifest = []
        for binding in self.instances:
            manifest.append(
                {
                    "kind": binding.kind,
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

    configuration: Mapping[str, object]
    plugin_graph: PluginGraph
    graph_hash: str
    snapshot_hash: str
    plugin_set: tuple[Mapping[str, object], ...] = ()

    def __post_init__(self) -> None:
        if not self.graph_hash or not self.snapshot_hash:
            raise ValueError("Run Snapshot identities must not be empty")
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
            "configuration": copy_value(configuration, frozen=False),
            "plugin_graph": self.plugin_graph.manifest(),
            "plugin_set": [copy_value(item, frozen=False) for item in self.plugin_set],
        }
        return RunSnapshot(
            configuration=configuration,
            plugin_graph=self.plugin_graph,
            graph_hash=self.graph_hash,
            snapshot_hash=canonical_hash(identity),
            plugin_set=self.plugin_set,
        )


def build_plugin_graph(compiled: BenchmarkCompilation, *, input_kind: InputKind) -> PluginGraph:
    dataset = compiled.dataset
    workload_compilation = compiled.workload
    protocol_instance = compiled.plugin("protocol")
    protocol = compiled.protocol
    target = protocol.target
    _LOG.info(
        "plugin_graph_build_begin input_kind=%s dataset_plugin=%s configured_plugins=%d",
        input_kind.value,
        compiled.plugin("dataset").plugin,
        len(compiled.instances),
    )
    workload = workload_compilation.workload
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
    if dataset.capabilities is not None and canonical_unit_kind not in dataset.capabilities.unit_kinds:
        raise ValueError(
            f"workload {workload.kind!r} requires {unit_kind!r} units, but "
            f"Dataset Provider supports {dataset.capabilities.unit_kinds!r}"
        )
    protocol_name = protocol_instance.plugin
    validate_protocol_capabilities(input_kind, protocol_name, protocol.capabilities)
    if target.protocol.stream and protocol.capabilities.get("streaming") == "unsupported":
        raise ValueError(f"protocol {protocol_name!r} does not support streaming responses")
    cancellation = workload_compilation.cancel
    if cancellation is not None:
        if cancellation.chunk is not None and not target.protocol.stream:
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
            compiled.plugin("workload"),
            protocol_instance,
            PluginInstance.builtin(
                name="chassis/client-health",
                plugin="chassis/client-health",
                kind="client-health",
                provider=ClientHealthContract(
                    compiled.chassis.quality.client_health.model_dump(mode="json")
                ),
                config=compiled.chassis.quality.client_health.model_dump(mode="json"),
                criticality="best-effort",
                capabilities={"authority": "diagnostic", "lifecycle": "trial"},
            ),
            *configured_target_diagnostics_bindings(target),
            PluginInstance.builtin(
                name="chassis/system-telemetry",
                plugin="chassis/system-telemetry",
                kind="host-telemetry",
                provider=HostTelemetryContract("system", "bounded-trial-window"),
                config={"sampling": "bounded-trial-window"},
                criticality="best-effort",
                capabilities={"authority": "diagnostic", "lifecycle": "trial"},
            ),
            *(
                instance
                for instance in compiled.instances
                if instance.kind in {"reporter", "exporter", "result-sink", "telemetry", "analyzer"}
            ),
        )
    )
    frozen_bindings = tuple(binding.with_order(order) for order, binding in enumerate(bindings))
    graph = PluginGraph(frozen_bindings)
    _LOG.info(
        "plugin_graph_build_complete instances=%d graph_hash=%s",
        len(frozen_bindings),
        graph.manifest_hash(),
    )
    return graph


def create_run_snapshot(
    compiled: BenchmarkCompilation,
    *,
    input_kind: InputKind,
    graph_builder=None,
) -> RunSnapshot:
    """Resolve and freeze the complete execution graph before Run I/O starts."""
    _LOG.info("run_snapshot_create_begin input_kind=%s", input_kind.value)
    graph = (build_plugin_graph if graph_builder is None else graph_builder)(
        compiled,
        input_kind=input_kind,
    )
    configuration = sanitize_persisted(
        {
            "benchmark": compiled.chassis.model_dump(mode="json"),
            "plugins": list(compiled.manifest()),
        }
    )
    plugin_set = tuple(sanitize_persisted(item) for item in compiled.manifest())
    identity = {
        "configuration": configuration,
        "plugin_graph": graph.manifest(),
        "plugin_set": list(plugin_set),
    }
    snapshot = RunSnapshot(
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
