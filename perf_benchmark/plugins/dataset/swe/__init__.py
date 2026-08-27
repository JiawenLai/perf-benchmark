"""swe Dataset Plugin: owns Normalizer and Activation descriptor."""

from __future__ import annotations

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
    ProfileDefinition,
)
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.common import source_dataset_descriptor
from perf_benchmark.plugins.dataset.swe.normalizer import SWEProfileNormalizer


PROFILE_DEFINITION = ProfileDefinition(
    name="swe",
    version="1",
    capabilities=ProfileCapabilities(
        (CanonicalInputKind.CHAT,),
        ("independent", "session"),
        allows_rejections=True,
    ),
    factory=SWEProfileNormalizer,
    settings_model=EmptyProfileSettings,
)

DESCRIPTOR = source_dataset_descriptor(
    plugin="swe-dataset",
    profile="swe",
    settings_model=EmptyProfileSettings,
    source=__name__,
    version="1",
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "PROFILE_DEFINITION",
    "SWEProfileNormalizer",
    "register",
]
