"""Catalog observation bindings for telemetry sinks and analyzers."""

from __future__ import annotations

from perf_benchmark.plugins.host.activation import PluginActivation
from perf_benchmark.plugins.host.contracts import AnalyzerDefinition, TelemetryDefinition


def configured_telemetry_bindings(config, activations=None) -> tuple[PluginActivation, ...]:
    del config
    return () if activations is None else tuple(activations)


def configured_analyzer_bindings(config, activations=None) -> tuple[PluginActivation, ...]:
    del config
    return () if activations is None else tuple(activations)


def telemetry_sinks_from_bindings(bindings: tuple[PluginActivation, ...]) -> tuple[object, ...]:
    sinks = []
    for binding in bindings:
        if "telemetry" not in binding.provides:
            continue
        definition = binding.factory
        if not isinstance(definition, TelemetryDefinition):
            raise TypeError("telemetry binding factory must be a TelemetryDefinition")
        sinks.append(definition.build_sink())
    return tuple(sinks)


def analyzer_definitions_from_bindings(
    bindings: tuple[PluginActivation, ...],
) -> tuple[AnalyzerDefinition, ...]:
    definitions = []
    for binding in bindings:
        if "analyzer" not in binding.provides:
            continue
        definition = binding.factory
        if not isinstance(definition, AnalyzerDefinition):
            raise TypeError("analyzer binding factory must be an AnalyzerDefinition")
        definitions.append(definition)
    return tuple(definitions)
