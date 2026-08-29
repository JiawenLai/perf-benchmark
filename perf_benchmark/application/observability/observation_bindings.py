"""Catalog observation bindings for telemetry sinks and analyzers."""

from __future__ import annotations

from perf_benchmark.plugins.host.registry import PluginInstance
from perf_benchmark.plugins.host.contracts import AnalyzerDefinition, TelemetryDefinition


def configured_telemetry_bindings(config, bindings=None) -> tuple[PluginInstance, ...]:
    del config
    return () if bindings is None else tuple(bindings)


def configured_analyzer_bindings(config, bindings=None) -> tuple[PluginInstance, ...]:
    del config
    return () if bindings is None else tuple(bindings)


def telemetry_sinks_from_bindings(bindings: tuple[PluginInstance, ...]) -> tuple[object, ...]:
    sinks = []
    for binding in bindings:
        if binding.kind != "telemetry":
            continue
        definition = binding.provider
        if not isinstance(definition, TelemetryDefinition):
            raise TypeError("telemetry binding provider must be a TelemetryDefinition")
        sinks.append(definition.build_sink())
    return tuple(sinks)


def analyzer_definitions_from_bindings(
    bindings: tuple[PluginInstance, ...],
) -> tuple[AnalyzerDefinition, ...]:
    definitions = []
    for binding in bindings:
        if binding.kind != "analyzer":
            continue
        definition = binding.provider
        if not isinstance(definition, AnalyzerDefinition):
            raise TypeError("analyzer binding provider must be an AnalyzerDefinition")
        definitions.append(definition)
    return tuple(definitions)
