from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from perf_benchmark.datasets.preparation import CanonicalInputKind, ProfileDetectionFact
from perf_benchmark.datasets.preparation.profiles import (
    DatasetProbe,
    ProfileCatalog,
    ProfileDefinition,
)


class PreparationRouteKind(str, Enum):
    SOURCE = "source"
    TOKENIZER_RANDOM = "tokenizer-random"
    TEXT_TOKEN_RANDOM = "text-token-random"
    EMPIRICAL_RANDOM = "empirical-random"


class PreparationSlot(str, Enum):
    PROFILE = "profile"


@dataclass(frozen=True, slots=True)
class ResolvedSlotBinding:
    slot: PreparationSlot
    contract_version: str
    definition: ProfileDefinition
    settings: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.contract_version:
            raise ValueError("slot contract version must not be empty")
        object.__setattr__(self, "settings", MappingProxyType(dict(self.settings)))


@dataclass(frozen=True, slots=True)
class ResolvedSourceRoute:
    profile: ResolvedSlotBinding
    kind: PreparationRouteKind = PreparationRouteKind.SOURCE
    source_locator: str | None = None
    input_kind: CanonicalInputKind = CanonicalInputKind.CHAT
    unit_kind: str = "independent"
    tokenizer: object | None = None
    conversation_partition: object | None = None
    profile_detection: tuple[ProfileDetectionFact, ...] = ()
    ingest_batch_rows: int = 1024
    ingest_batch_bytes: int = 8 * 1024 * 1024

    def __post_init__(self) -> None:
        if self.profile.slot is not PreparationSlot.PROFILE:
            raise ValueError("source route profile binding must fill the Profile Slot")


@dataclass(frozen=True, slots=True)
class ResolvedTokenizerRandomRoute:
    generation: object
    input_kind: CanonicalInputKind
    unit_kind: str
    tokenizer: object
    memory_budget_mb: int = 512
    kind: PreparationRouteKind = PreparationRouteKind.TOKENIZER_RANDOM


@dataclass(frozen=True, slots=True)
class ResolvedTextTokenRandomRoute:
    profile: ResolvedSlotBinding
    source_locator: str
    generation: object
    input_kind: CanonicalInputKind
    unit_kind: str
    tokenizer: object
    memory_budget_mb: int = 512
    conversation_partition: object | None = None
    profile_detection: tuple[ProfileDetectionFact, ...] = ()
    kind: PreparationRouteKind = PreparationRouteKind.TEXT_TOKEN_RANDOM
    ingest_batch_rows: int = 1024
    ingest_batch_bytes: int = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ResolvedEmpiricalRandomRoute:
    profile: ResolvedSlotBinding
    source_locator: str
    generation: object
    input_kind: CanonicalInputKind
    unit_kind: str
    tokenizer: object
    memory_budget_mb: int = 512
    conversation_partition: object | None = None
    profile_detection: tuple[ProfileDetectionFact, ...] = ()
    kind: PreparationRouteKind = PreparationRouteKind.EMPIRICAL_RANDOM
    ingest_batch_rows: int = 1024
    ingest_batch_bytes: int = 8 * 1024 * 1024


def resolve_source_route(
    *,
    profile: str,
    profile_settings: Mapping[str, Any] | None = None,
    profile_catalog: ProfileCatalog | None = None,
    ingest_batch_rows: int = 1024,
    ingest_batch_bytes: int = 8 * 1024 * 1024,
) -> ResolvedSourceRoute:
    profiles = profile_catalog or ProfileCatalog.discover()
    return ResolvedSourceRoute(
        profile=ResolvedSlotBinding(
            PreparationSlot.PROFILE,
            "dataset-profile-v1",
            profiles.resolve(profile),
            profile_settings or {},
        ),
        ingest_batch_rows=ingest_batch_rows,
        ingest_batch_bytes=ingest_batch_bytes,
    )


def resolve_preparation_route(
    intent,
    *,
    probe: DatasetProbe | None = None,
    profile_catalog: ProfileCatalog | None = None,
):
    from perf_benchmark.datasets.preparation.configuration import (
        EmpiricalRandomGenerationConfig,
        TextTokenRandomGenerationConfig,
        TokenizerRandomGenerationConfig,
    )
    from perf_benchmark.datasets.preparation.configuration import UserIdleGapPartitionConfig
    from perf_benchmark.datasets.preparation.construction import (
        ConversationKeyPartition,
        UserIdleGapPartition,
    )
    from datetime import timedelta

    partition = None
    if intent.conversation_partition is not None:
        if isinstance(intent.conversation_partition, UserIdleGapPartitionConfig):
            partition = UserIdleGapPartition(
                timedelta(seconds=intent.conversation_partition.idle_gap_seconds)
            )
        else:
            partition = ConversationKeyPartition()

    generation = intent.generation
    if isinstance(generation, TokenizerRandomGenerationConfig) and not isinstance(
        generation, TextTokenRandomGenerationConfig
    ):
        return ResolvedTokenizerRandomRoute(
            generation=generation,
            input_kind=generation.input_kind,
            unit_kind=intent.unit_kind,
            tokenizer=intent.tokenizer,
            memory_budget_mb=intent.memory_budget_mb,
        )

    profiles = profile_catalog or ProfileCatalog.discover()
    if intent.source_locator is None:
        raise ValueError("source-backed preparation requires a Dataset Resource Locator")
    profile_detection = ()
    if intent.profile_request == "auto":
        if probe is None:
            raise ValueError("automatic Profile resolution requires a bounded Dataset Probe")
        profile_definition, profile_detection = profiles.detect(probe)
    else:
        profile_definition = profiles.resolve(intent.profile_request)
    profile_binding = ResolvedSlotBinding(
        PreparationSlot.PROFILE,
        "dataset-profile-v1",
        profile_definition,
        profile_definition.validate_settings(intent.profile_settings),
    )
    if intent.unit_kind not in profile_definition.capabilities.unit_kinds:
        raise ValueError(
            f"dataset Profile {profile_definition.name!r} does not support "
            f"{intent.unit_kind!r} workload units"
        )
    if profile_definition.capabilities.tokenizer_required and intent.tokenizer is None:
        raise ValueError(f"dataset Profile {profile_definition.name!r} requires a tokenizer")
    if generation is None:
        input_kinds = profile_definition.capabilities.input_kinds
        if len(input_kinds) != 1:
            raise ValueError(
                f"dataset Profile {profile_definition.name!r} must resolve one input kind"
            )
        return ResolvedSourceRoute(
            profile_binding,
            source_locator=intent.source_locator,
            input_kind=input_kinds[0],
            unit_kind=intent.unit_kind,
            tokenizer=intent.tokenizer,
            conversation_partition=partition,
            profile_detection=profile_detection,
            ingest_batch_rows=intent.ingest_batch_rows,
            ingest_batch_bytes=intent.ingest_batch_bytes,
        )
    assert intent.source_locator is not None and intent.tokenizer is not None
    values = dict(
        profile=profile_binding,
        source_locator=intent.source_locator,
        generation=generation,
        input_kind=generation.input_kind,
        unit_kind=intent.unit_kind,
        tokenizer=intent.tokenizer,
        memory_budget_mb=intent.memory_budget_mb,
        conversation_partition=partition,
        profile_detection=profile_detection,
        ingest_batch_rows=intent.ingest_batch_rows,
        ingest_batch_bytes=intent.ingest_batch_bytes,
    )
    if isinstance(generation, TextTokenRandomGenerationConfig):
        return ResolvedTextTokenRandomRoute(**values)
    if isinstance(generation, EmpiricalRandomGenerationConfig):
        return ResolvedEmpiricalRandomRoute(**values)
    raise TypeError(f"unsupported generation configuration: {type(generation)!r}")


__all__ = [
    "PreparationRouteKind", "PreparationSlot", "ResolvedEmpiricalRandomRoute",
    "ResolvedSlotBinding", "ResolvedSourceRoute", "ResolvedTextTokenRandomRoute",
    "ResolvedTokenizerRandomRoute", "resolve_preparation_route", "resolve_source_route",
]
