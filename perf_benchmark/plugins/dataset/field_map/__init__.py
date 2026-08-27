"""field-map Dataset Plugin: owns settings, Normalizer, and Activation descriptor."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, StrictStr

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCapabilities,
    ProfileDefinition,
)
from perf_benchmark.plugins.catalog import IndependentPluginCatalog
from perf_benchmark.plugins.dataset.common import source_dataset_descriptor
from perf_benchmark.plugins.dataset.field_map.normalizer import FieldMapRecordNormalizer


class FieldMapSettings(BaseModel):
    """Temporary flat field remapping into a chat Canonical record."""

    model_config = ConfigDict(extra="forbid", strict=True)

    prompt: StrictStr = Field(min_length=1)
    answer: StrictStr | None = None
    id: StrictStr | None = None


PROFILE_DEFINITION = ProfileDefinition(
    name="field-map",
    version="1",
    capabilities=ProfileCapabilities((CanonicalInputKind.CHAT,), ("independent",)),
    factory=FieldMapRecordNormalizer,
    settings_model=FieldMapSettings,
)

DESCRIPTOR = source_dataset_descriptor(
    plugin="field-map-dataset",
    profile="field-map",
    settings_model=FieldMapSettings,
    source=__name__,
    version="1",
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "FieldMapRecordNormalizer",
    "FieldMapSettings",
    "PROFILE_DEFINITION",
    "register",
]
