from __future__ import annotations

from dataclasses import replace

from perf_benchmark.application.assembly import ComponentGraph, ResolvedSlot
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
    resolve_warmup_config,
)
from perf_benchmark.application.server_diagnostics import (
    SERVER_DIAGNOSTICS,
    configured_server_diagnostics_bindings,
)
from perf_benchmark.datasets.pipeline.selection_plugins import ORDERERS, SELECTORS
from perf_benchmark.datasets.preparation.profiles import ProfileCatalog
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
    SELECTORS,
    ORDERERS,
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
    "selector": (1, None),
    "orderer": (1, 1),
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


def build_component_graph(config, *, target_api_key: str = "") -> ComponentGraph:
    from perf_benchmark.application.scheduling import resolve_scheduling_resolution

    freeze_plugin_registries()
    profile = (
        None
        if config.dataset.profile is None
        else ProfileCatalog.discover().resolve(config.dataset.profile)
    )
    controller = CONTROLLERS.resolve(config.workload.kind)
    unit_kind = getattr(controller.factory, "unit_kind", None)
    canonical_unit_kind = "session" if unit_kind == "conversation" else unit_kind
    if profile is not None and canonical_unit_kind not in profile.capabilities.unit_kinds:
        raise ValueError(
            f"workload {config.workload.kind!r} requires {unit_kind!r} units, but "
            f"dataset Profile {profile.name!r} supports {profile.capabilities.unit_kinds!r}"
        )
    protocol = PROTOCOLS.resolve(config.target.protocol.kind)
    profile_inputs = (
        frozenset()
        if profile is None
        else frozenset(item.value for item in profile.capabilities.input_kinds)
    )
    protocol_inputs = frozenset(protocol.capabilities.get("input_kinds", ()))
    if profile is not None and not profile_inputs.issubset(protocol_inputs):
        raise ValueError(
            f"dataset Profile {profile.name!r} produces {sorted(profile_inputs)!r}, "
            f"but protocol {protocol.name!r} accepts {sorted(protocol_inputs)!r}"
        )
    if config.target.protocol.stream and protocol.capabilities.get("streaming") == "unsupported":
        raise ValueError(f"protocol {protocol.name!r} does not support streaming responses")
    middleware_bindings = configured_request_middleware_bindings(
        config.target,
        dict(protocol.factory.target_overrides).get("request_id_header"),
        target_api_key,
    )

    bindings = []
    selectors = config.selection.selectors
    if not selectors:
        from perf_benchmark.config.models import AllSelectorPluginConfig

        selectors = (AllSelectorPluginConfig(),)
    bindings.append(
        ORDERERS.binding(
            config.selection.orderer.kind,
            config=config.selection.orderer.model_dump(mode="json", exclude={"kind"}),
        )
    )
    bindings.extend(
        SELECTORS.binding(
            item.kind,
            config=item.model_dump(mode="json", exclude={"kind"}),
            order=index,
        )
        for index, item in enumerate(selectors)
    )
    trial_config = config.trials
    warmup_config = resolve_warmup_config(config.workload, config.warmup)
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
    scheduling_resolution = resolve_scheduling_resolution(config.workload)
    bindings.extend(
        (
            *scheduling_resolution.bindings,
            protocol_binding(config.target),
            *middleware_bindings,
            *configured_response_observer_bindings(config.target),
            *configured_server_diagnostics_bindings(config.target, target_api_key),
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


def load_builtin_plugins() -> None:
    if missing := [registry.category for registry in _PLUGIN_REGISTRIES if not registry.names()]:
        raise RuntimeError(f"builtin plugin categories are empty: {missing}")


def freeze_plugin_registries() -> None:
    load_builtin_plugins()
    for registry in _PLUGIN_REGISTRIES:
        registry.freeze()
