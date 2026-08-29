"""Catalog observation bindings for telemetry sinks and analyzers."""

from __future__ import annotations

from perf_benchmark.plugins.catalog import PluginBinding
from perf_benchmark.plugins.contracts import AnalyzerDefinition, TelemetryDefinition


def configured_telemetry_bindings(config, activations=None) -> tuple[PluginBinding, ...]:
    del config
    return () if activations is None else tuple(activations)


def configured_analyzer_bindings(config, activations=None) -> tuple[PluginBinding, ...]:
    del config
    return () if activations is None else tuple(activations)


def telemetry_sinks_from_bindings(bindings: tuple[PluginBinding, ...]) -> tuple[object, ...]:
    sinks = []
    for binding in bindings:
        if "telemetry" not in binding.provides:
            continue
        definition = binding.provider
        if not isinstance(definition, TelemetryDefinition):
            raise TypeError("telemetry binding provider must be a TelemetryDefinition")
        sinks.append(definition.build_sink())
    return tuple(sinks)


def analyzer_definitions_from_bindings(
    bindings: tuple[PluginBinding, ...],
) -> tuple[AnalyzerDefinition, ...]:
    definitions = []
    for binding in bindings:
        if "analyzer" not in binding.provides:
            continue
        definition = binding.provider
        if not isinstance(definition, AnalyzerDefinition):
            raise TypeError("analyzer binding provider must be an AnalyzerDefinition")
        definitions.append(definition)
    return tuple(definitions)
