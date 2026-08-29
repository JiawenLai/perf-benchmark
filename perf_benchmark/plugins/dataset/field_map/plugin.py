"""field-map Dataset Plugin: owns settings, Normalizer, and PluginSpec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictStr

from perf_benchmark.corpus import InputKind
from perf_benchmark.datasets.preparation.profiles import ProfileCapabilities
from perf_benchmark.plugins.dataset.contract import SourceDatasetPlugin
from perf_benchmark.plugins.dataset.field_map.normalizer import FieldMapRecordNormalizer


class FieldMapSettings(BaseModel):
    """Temporary flat field remapping into a chat Canonical record."""

    model_config = ConfigDict(extra="forbid", strict=True)

    prompt: StrictStr = Field(min_length=1)
    answer: StrictStr | None = None
    id: StrictStr | None = None


class FieldMapDatasetPlugin(SourceDatasetPlugin):
    profile = "field-map"
    settings_model = FieldMapSettings
    capabilities = ProfileCapabilities((InputKind.CHAT,), ("independent",))

    def create_normalizer(self, settings: Mapping[str, Any]) -> FieldMapRecordNormalizer:
        return FieldMapRecordNormalizer(settings)


PLUGIN = FieldMapDatasetPlugin()
SPEC = PLUGIN.spec()
PROFILE_DEFINITION = PLUGIN.profile_definition


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "SPEC",
    "FieldMapDatasetPlugin",
    "FieldMapRecordNormalizer",
    "FieldMapSettings",
    "PLUGIN",
    "PROFILE_DEFINITION",
    "register",
]
