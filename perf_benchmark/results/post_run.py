from __future__ import annotations

from perf_benchmark.plugins.host.activation import PluginBinding
from perf_benchmark.plugins.host.catalog import frozen_catalog


def _binding(contract: str, plugin: str, config: dict[str, object]) -> PluginBinding:
    catalog = frozen_catalog()
    activation = catalog.activate(
        {
            "name": plugin,
            "plugin": plugin,
            "config": config,
        },
        expected_scope="execution",
    )
    return catalog.bind(activation, contract, None)


def configured_reporter_bindings(config, bindings=None) -> tuple[PluginBinding, ...]:
    if bindings is not None:
        return tuple(bindings)
    return tuple(
        _binding("reporter", f"{item.kind}-reporter", item.model_dump(mode="json", exclude={"kind"}))
        for item in config.results.reporters
    )


def configured_result_sink_bindings(config, bindings=None) -> tuple[PluginBinding, ...]:
    if bindings is not None:
        return tuple(bindings)
    return tuple(
        _binding("result-sink", f"{item.kind}-result-sink", item.model_dump(mode="json", exclude={"kind"}))
        for item in config.results.sinks
    )
