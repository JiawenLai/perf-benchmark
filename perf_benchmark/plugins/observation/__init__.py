"""Observation Plugin roster (Catalog telemetry / analyzer)."""

from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.observation.bottleneck_analyzer import (
    register as register_bottleneck_analyzer,
)
from perf_benchmark.plugins.observation.prometheus_telemetry import (
    register as register_prometheus_telemetry,
)


def register(catalog: IndependentPluginCatalog) -> None:
    register_prometheus_telemetry(catalog)
    register_bottleneck_analyzer(catalog)


__all__ = ["register"]
