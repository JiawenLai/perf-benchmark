from __future__ import annotations

from dataclasses import replace

from perf_benchmark.plugins.catalog import PluginActivation, frozen_catalog


def _binding(contract: str, plugin: str, config: dict[str, object]) -> PluginActivation:
    catalog = frozen_catalog()
    activation = catalog.activate(
        {
            "name": plugin.removeprefix("builtin/").removesuffix("-reporter").removesuffix("-result-sink"),
            "plugin": plugin,
            "config": config,
        },
        expected_scope="execution",
    )
    provider = catalog.create_provider(activation, contract, None)
    return replace(activation, factory=provider)


def configured_reporter_bindings(config, activations=None) -> tuple[PluginActivation, ...]:
    if activations is not None:
        return tuple(activations)
    return tuple(
        _binding("reporter", f"builtin/{item.kind}-reporter", item.model_dump(mode="json", exclude={"kind"}))
        for item in config.results.reporters
    )


def configured_result_sink_bindings(config, activations=None) -> tuple[PluginActivation, ...]:
    if activations is not None:
        return tuple(activations)
    return tuple(
        _binding("result-sink", f"builtin/{item.kind}-result-sink", item.model_dump(mode="json", exclude={"kind"}))
        for item in config.results.sinks
    )
