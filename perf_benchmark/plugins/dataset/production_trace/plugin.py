"""production-trace Dataset Plugin: owns Normalizer and PluginSpec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.corpus import InputKind
from perf_benchmark.plugins.host.contracts import DatasetCapabilities
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.production_trace.normalizer import (
    ProductionTraceRecordNormalizer,
    ProductionTraceSettings,
)


class ProductionTraceDatasetPlugin(SourceDatasetPlugin):
    plugin = "production-trace-dataset"
    version = "2"
    settings_model = ProductionTraceSettings
    capabilities = DatasetCapabilities((InputKind.CHAT,), ("independent",))

    def create_normalizer(
        self, settings: Mapping[str, Any]
    ) -> ProductionTraceRecordNormalizer:
        return ProductionTraceRecordNormalizer(settings)


PLUGIN = ProductionTraceDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SPEC",
    "PLUGIN",
    "ProductionTraceDatasetPlugin",
    "ProductionTraceRecordNormalizer",
    "ProductionTraceSettings",
    "register",
]
