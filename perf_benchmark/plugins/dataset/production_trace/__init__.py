"""production-trace Dataset Plugin: owns Normalizer and Activation descriptor."""

from __future__ import annotations

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCapabilities,
    ProfileDefinition,
)
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.common import source_dataset_descriptor
from perf_benchmark.plugins.dataset.production_trace.normalizer import (
    ProductionTraceRecordNormalizer,
    ProductionTraceSettings,
)


PROFILE_DEFINITION = ProfileDefinition(
    name="production-trace",
    version="2",
    capabilities=ProfileCapabilities((CanonicalInputKind.CHAT,), ("independent",)),
    factory=ProductionTraceRecordNormalizer,
    settings_model=ProductionTraceSettings,
)

DESCRIPTOR = source_dataset_descriptor(
    plugin="production-trace-dataset",
    profile="production-trace",
    settings_model=ProductionTraceSettings,
    source=__name__,
    version="2",
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "ProductionTraceRecordNormalizer",
    "ProductionTraceSettings",
    "PROFILE_DEFINITION",
    "register",
]
