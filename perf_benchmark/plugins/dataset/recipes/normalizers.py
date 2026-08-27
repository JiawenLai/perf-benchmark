"""Mapped-recipe Record Normalizers owned by the Dataset Plugin package."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
)
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_result,
    source_values,
)
from perf_benchmark.datasets.preparation.profiles import (
    EmptyProfileSettings,
    ProfileCapabilities,
    ProfileDefinition,
)
from perf_benchmark.datasets.preparation import profiles as profile_support
from perf_benchmark.datasets.recipes import DATASET_RECIPES


class MappedRecipeRecordNormalizer:
    """Normalize a Chassis recipe ``MappedDatasetSpec`` into chat Canonical records."""

    def __init__(self, profile: str, spec: object) -> None:
        self.profile = profile
        self.spec = spec

    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult:
        return canonical_result(
            batch,
            (self._normalize(batch, index) for index in range(batch.records.num_rows)),
            accepted_source_counts=_accepted_one_per_source(batch),
        )

    def _normalize(self, batch: ProfileInputBatch, index: int) -> CanonicalWorkloadRecord:
        source_ref = batch.context.source_references[index]
        source_order = batch.context.source_orders[index]
        row = _row(batch, index)
        mapped = self.spec.map_record(row)
        request_id = row.get("id", row.get("task_id")) or mapped.source_request_id
        return CanonicalWorkloadRecord(
            source_request_id=str(request_id or profile_support._stable_id(source_ref)),
            request_projection_id=str(request_id or profile_support._stable_id(source_ref)),
            model_input=ChatInput((Message("user", mapped.prompt),)),
            input_kind=CanonicalInputKind.CHAT,
            source_order=source_order,
            historical_usage=HistoricalTokenUsage(
                profile_support._optional_non_negative_int(row.get("input_len"), source_ref),
                profile_support._optional_non_negative_int(row.get("output_len"), source_ref),
            ),
            historical_response=mapped.answer,
            metadata={
                "recipe": self.profile,
                "answer_chars": None if mapped.answer is None else len(mapped.answer),
            },
        )


def _row(batch: ProfileInputBatch, index: int) -> dict[str, Any]:
    row = source_values(batch, index)
    if not isinstance(row, Mapping):
        raise ValueError(
            f"{batch.context.source_references[index]}: expected an object"
        )
    return dict(row)


def _accepted_one_per_source(batch: ProfileInputBatch) -> dict[str, int]:
    return {source_ref: 1 for source_ref in batch.context.source_references}


def _recipe_definition(name: str, spec: object) -> ProfileDefinition:
    return ProfileDefinition(
        name=name,
        version="1",
        capabilities=ProfileCapabilities(
            (CanonicalInputKind.CHAT,),
            ("independent",),
            tokenizer_supported=True,
        ),
        factory=lambda _settings, profile=name, recipe=spec: MappedRecipeRecordNormalizer(
            profile, recipe
        ),
        settings_model=EmptyProfileSettings,
    )


RECIPE_PROFILE_NAMES = tuple(DATASET_RECIPES)

RECIPE_PROFILE_DEFINITIONS = tuple(
    _recipe_definition(name, spec) for name, spec in DATASET_RECIPES.items()
)

__all__ = [
    "MappedRecipeRecordNormalizer",
    "RECIPE_PROFILE_DEFINITIONS",
    "RECIPE_PROFILE_NAMES",
]
