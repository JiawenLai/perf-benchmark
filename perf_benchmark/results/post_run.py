from __future__ import annotations

from perf_benchmark.plugins.host.registry import PluginInstance
from perf_benchmark.plugins.host.registry import plugin_registry


def _binding(contract: str, plugin: str, config: dict[str, object]) -> PluginInstance:
    return plugin_registry().create(
        contract,
        plugin,
        config,
        context=None,
        instance_name=plugin,
    )


def configured_reporter_bindings(config, bindings=None) -> tuple[PluginInstance, ...]:
    if bindings is not None:
        return tuple(bindings)
    return tuple(
        _binding("reporter", f"{item.kind}-reporter", item.model_dump(mode="json", exclude={"kind"}))
        for item in config.results.reporters
    )


def configured_result_sink_bindings(config, bindings=None) -> tuple[PluginInstance, ...]:
    if bindings is not None:
        return tuple(bindings)
    return tuple(
        _binding("result-sink", f"{item.kind}-result-sink", item.model_dump(mode="json", exclude={"kind"}))
        for item in config.results.sinks
    )
