"""swe Dataset Plugin: owns Normalizer and PluginSpec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.corpus import InputKind
from perf_benchmark.plugins.dataset.support import EmptyDatasetSettings
from perf_benchmark.plugins.host.contracts import DatasetCapabilities
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.swe.normalizer import SWENormalizer


class SweDatasetPlugin(SourceDatasetPlugin):
    plugin = "swe-dataset"
    settings_model = EmptyDatasetSettings
    capabilities = DatasetCapabilities(
        (InputKind.CHAT,),
        ("independent", "session"),
        allows_rejections=True,
    )

    def create_normalizer(self, settings: Mapping[str, Any]) -> SWENormalizer:
        return SWENormalizer(settings)


PLUGIN = SweDatasetPlugin()
SPEC = PLUGIN.spec()


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SPEC",
    "PLUGIN",
    "SWENormalizer",
    "SweDatasetPlugin",
    "register",
]
