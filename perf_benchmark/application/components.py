from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace

from perf_benchmark.application.controllers import (
    ADMISSION_POLICIES,
    CONTEXT_POLICIES,
    CONTROLLERS,
    THINK_TIME_POLICIES,
)
from perf_benchmark.application.subscribers import SUBSCRIBERS, configured_subscriber_bindings
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.datasets.pipeline.composition import (
    ResolvedDatasetPlan,
    resolve_dataset_plan,
)
from perf_benchmark.datasets.pipeline.sampling import SamplingConfig
from perf_benchmark.datasets.pipeline.selection_plugins import (
    ORDERERS,
    SELECTORS,
)
from perf_benchmark.datasets.plugins import (
    ADAPTERS,
    BUILDERS,
    READERS,
    TRANSFORMS,
    load_builtin_dataset_plugins,
)
from perf_benchmark.engine.observers import RESPONSE_OBSERVERS, response_observer_bindings
from perf_benchmark.protocols.http import REQUEST_MIDDLEWARES, build_request_middlewares
from perf_benchmark.protocols.plugins import PROTOCOLS, protocol_binding, resolve_protocol
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.post_run import RESULT_SINKS, result_sink_binding
from perf_benchmark.results.reports import COMPARISON_EXPORTERS, TRIAL_EXPORTERS


@dataclass(frozen=True, slots=True)
class ComponentGraph:
    bindings: tuple[PluginBinding, ...]

    def plugins(self, category: str) -> tuple[PluginBinding, ...]:
        return tuple(item for item in self.bindings if item.category == category)

    def plugin(self, category: str) -> PluginBinding:
        (plugin,) = self.plugins(category)
        return plugin

    def manifest(self) -> list[dict[str, object]]:
        return [binding.as_dict() for binding in self.bindings]

    def manifest_hash(self) -> str:
        return hashlib.sha256(
            json.dumps(
                self.manifest(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()

    def dataset_plan(self) -> ResolvedDatasetPlan:
        return ResolvedDatasetPlan.from_bindings(self.bindings)


_PLUGIN_REGISTRIES = (
    READERS,
    ADAPTERS,
    BUILDERS,
    TRANSFORMS,
    SELECTORS,
    ORDERERS,
    THINK_TIME_POLICIES,
    CONTEXT_POLICIES,
    ADMISSION_POLICIES,
    CONTROLLERS,
    PROTOCOLS,
    REQUEST_MIDDLEWARES,
    RESPONSE_OBSERVERS,
    SUBSCRIBERS,
    RESULT_SINKS,
    TRIAL_EXPORTERS,
    COMPARISON_EXPORTERS,
)


def build_component_graph(config) -> ComponentGraph:
    from perf_benchmark.application.scheduling import workload_plugin_bindings

    freeze_plugin_registries()
    dataset_plan = resolve_dataset_plan(config.dataset, config.workload)
    adapter = dataset_plan.adapter
    protocol = resolve_protocol(config.target.protocol)
    adapter_inputs = frozenset(adapter.capabilities.get("input_kinds", ()))
    protocol_inputs = frozenset(protocol.capabilities.get("input_kinds", ()))
    if not adapter_inputs.issubset(protocol_inputs):
        raise ValueError(
            f"dataset adapter {adapter.name!r} produces {sorted(adapter_inputs)!r}, "
            f"but protocol {protocol.name!r} accepts {sorted(protocol_inputs)!r}"
        )
    if config.target.stream and protocol.capabilities.get("streaming") == "unsupported":
        raise ValueError(f"protocol {protocol.name!r} does not support streaming responses")

    sampling = SamplingConfig(**config.sampling.model_dump())
    bindings = list(dataset_plan.bindings)
    bindings.extend(
        (
            SELECTORS.binding(
                sampling.selector,
                config=config.sampling.model_dump(mode="json"),
                order=4,
            ),
            ORDERERS.binding(
                sampling.orderer,
                config=config.sampling.model_dump(mode="json"),
                order=5,
            ),
            *workload_plugin_bindings(config.workload),
            protocol_binding(config.target),
            *response_observer_bindings(),
            *configured_subscriber_bindings(
                include_first_turn=getattr(config.workload, "warmup_first_turn", False)
            ),
        )
    )
    for order, middleware in enumerate(
        build_request_middlewares(
            config.target,
            config.target.timeout_s,
            dict(protocol.factory.target_overrides).get("request_id_header"),
        ),
        start=1,
    ):
        manifest = middleware.manifest()
        bindings.append(
            PluginBinding(
                category="request-middleware",
                name=str(manifest["name"]),
                version=str(manifest["version"]),
                config=dict(manifest["config"]),
                order=order,
                factory=middleware,
            )
        )
    if config.output.remote_enabled:
        bindings.append(result_sink_binding(MYSQL_POST_PROCESS_KIND, config.output.remote))
    return ComponentGraph(
        tuple(replace(binding, order=order) for order, binding in enumerate(bindings))
    )


def load_builtin_plugins() -> None:
    load_builtin_dataset_plugins()
    if missing := [registry.category for registry in _PLUGIN_REGISTRIES if not registry.names()]:
        raise RuntimeError(f"builtin plugin categories are empty: {missing}")


def freeze_plugin_registries() -> None:
    load_builtin_plugins()
    for registry in _PLUGIN_REGISTRIES:
        registry.freeze()
