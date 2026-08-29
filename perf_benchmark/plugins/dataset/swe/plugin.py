"""swe Dataset Plugin: owns Normalizer and PluginSpec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.corpus import InputKind
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
)
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.swe.normalizer import SWENormalizer


class SweDatasetPlugin(SourceDatasetPlugin):
    profile = "swe"
    settings_model = EmptyProfileSettings
    capabilities = ProfileCapabilities(
        (InputKind.CHAT,),
        ("independent", "session"),
        allows_rejections=True,
    )

    def create_normalizer(self, settings: Mapping[str, Any]) -> SWENormalizer:
        return SWENormalizer(settings)


PLUGIN = SweDatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SPEC",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "SWENormalizer",
    "SweDatasetPlugin",
    "register",
]
