"""swe Dataset Plugin: owns Normalizer and Activation descriptor."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
)
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.swe.normalizer import SWEProfileNormalizer


class SweDatasetPlugin(SourceDatasetPlugin):
    profile = "swe"
    settings_model = EmptyProfileSettings
    capabilities = ProfileCapabilities(
        (CanonicalInputKind.CHAT,),
        ("independent", "session"),
        allows_rejections=True,
    )

    def create_normalizer(self, settings: Mapping[str, Any]) -> SWEProfileNormalizer:
        return SWEProfileNormalizer(settings)


PLUGIN = SweDatasetPlugin()
DESCRIPTOR = PLUGIN.descriptor()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "DESCRIPTOR",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "SWEProfileNormalizer",
    "SweDatasetPlugin",
    "register",
]
