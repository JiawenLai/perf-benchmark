"""production-trace Dataset Plugin: owns Normalizer and Activation descriptor."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import ProfileCapabilities
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.production_trace.normalizer import (
    ProductionTraceRecordNormalizer,
    ProductionTraceSettings,
)


class ProductionTraceDatasetPlugin(SourceDatasetPlugin):
    profile = "production-trace"
    version = "2"
    settings_model = ProductionTraceSettings
    capabilities = ProfileCapabilities((CanonicalInputKind.CHAT,), ("independent",))

    def create_normalizer(
        self, settings: Mapping[str, Any]
    ) -> ProductionTraceRecordNormalizer:
        return ProductionTraceRecordNormalizer(settings)


PLUGIN = ProductionTraceDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "ProductionTraceDatasetPlugin",
    "ProductionTraceRecordNormalizer",
    "ProductionTraceSettings",
    "register",
]
