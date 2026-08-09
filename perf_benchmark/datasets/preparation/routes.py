from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCatalog,
    ProfileDefinition,
)


PROFILE_SLOT_CONTRACT_VERSION = "dataset-profile-v1"


class PreparationRouteKind(str, Enum):
    SOURCE = "source"
    TOKENIZER_RANDOM = "tokenizer-random"
    TEXT_TOKEN_RANDOM = "text-token-random"
    EMPIRICAL_RANDOM = "empirical-random"


class PreparationSlot(str, Enum):
    PROFILE = "profile"


@dataclass(frozen=True, slots=True)
class PreparationBinding:
    slot: str
    contract_version: str
    name: str
    version: str
    settings: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", _freeze_mapping(self.settings))

    def as_dict(self) -> dict[str, object]:
        return {
            "slot": self.slot,
            "contract_version": self.contract_version,
            "name": self.name,
            "version": self.version,
            "settings": self.settings,
        }


@dataclass(frozen=True, slots=True)
class ResolvedSlotBinding:
    slot: PreparationSlot
    contract_version: str
    definition: ProfileDefinition
    settings: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.contract_version:
            raise ValueError("slot contract version must not be empty")
        try:
            validated = self.definition.validate_settings(self.settings)
            object.__setattr__(self, "settings", _freeze_mapping(validated))
        except Exception as error:
            raise ProfilePreparationError(
                f"{self.definition.name}@{self.definition.version}",
                error,
                code="profile_settings_invalid",
                stage="profile_settings",
            ) from None

    def instantiate(self) -> object:
        return self.definition.instantiate(self.settings)


@dataclass(frozen=True, slots=True)
class ResolvedSourceRoute:
    profile: ResolvedSlotBinding
    kind: PreparationRouteKind = PreparationRouteKind.SOURCE
    source_locator: str | None = None
    input_kind: CanonicalInputKind = CanonicalInputKind.CHAT
    unit_kind: str = "independent"
    tokenizer: object | None = None
    conversation_partition: object | None = None
    memory_budget_mb: int = 512
    ingest_batch_rows: int = 1024
    ingest_batch_bytes: int = 8 * 1024 * 1024

    def __post_init__(self) -> None:
        _validate_profile_slot(self.profile)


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
    kind: PreparationRouteKind = PreparationRouteKind.TEXT_TOKEN_RANDOM
    ingest_batch_rows: int = 1024
    ingest_batch_bytes: int = 8 * 1024 * 1024

    def __post_init__(self) -> None:
        _validate_profile_slot(self.profile)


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
    kind: PreparationRouteKind = PreparationRouteKind.EMPIRICAL_RANDOM
    ingest_batch_rows: int = 1024
    ingest_batch_bytes: int = 8 * 1024 * 1024

    def __post_init__(self) -> None:
        _validate_profile_slot(self.profile)


def resolve_source_route(
    *,
    profile: str,
    profile_settings: Mapping[str, Any] | None = None,
    profile_catalog: ProfileCatalog | None = None,
    ingest_batch_rows: int = 1024,
    ingest_batch_bytes: int = 8 * 1024 * 1024,
) -> ResolvedSourceRoute:
    return ResolvedSourceRoute(
        profile=resolve_profile_binding(
            profile,
            profile_settings or {},
            profile_catalog=profile_catalog,
        ),
        ingest_batch_rows=ingest_batch_rows,
        ingest_batch_bytes=ingest_batch_bytes,
    )


def resolve_profile_binding(
    profile: str,
    profile_settings: Mapping[str, Any],
    *,
    profile_catalog: ProfileCatalog | None = None,
) -> ResolvedSlotBinding:
    profiles = profile_catalog or ProfileCatalog.discover()
    return ResolvedSlotBinding(
        PreparationSlot.PROFILE,
        PROFILE_SLOT_CONTRACT_VERSION,
        profiles.resolve(profile),
        profile_settings,
    )


def resolve_preparation_route(
    intent,
    *,
    profile_binding: ResolvedSlotBinding | None,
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
        if profile_binding is not None:
            raise ValueError("tokenizer-random preparation forbids a Profile binding")
        return ResolvedTokenizerRandomRoute(
            generation=generation,
            input_kind=generation.input_kind,
            unit_kind=intent.unit_kind,
            tokenizer=intent.tokenizer,
            memory_budget_mb=intent.memory_budget_mb,
        )

    if intent.source_locator is None:
        raise ValueError("source-backed preparation requires a Dataset Resource Locator")
    if intent.profile is None:
        raise ValueError("dataset.profile is required for source-backed preparation")
    if profile_binding is None or profile_binding.definition.name != intent.profile:
        raise ValueError("resolved Profile binding does not match dataset.profile")
    _validate_profile_slot(profile_binding)
    profile_definition = profile_binding.definition
    if intent.unit_kind not in profile_definition.capabilities.unit_kinds:
        raise ValueError(
            f"dataset Profile {profile_definition.name!r} does not support "
            f"{intent.unit_kind!r} workload units"
        )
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
            memory_budget_mb=intent.memory_budget_mb,
            ingest_batch_rows=intent.ingest_batch_rows,
            ingest_batch_bytes=intent.ingest_batch_bytes,
        )
    assert intent.source_locator is not None
    values = dict(
        profile=profile_binding,
        source_locator=intent.source_locator,
        generation=generation,
        input_kind=generation.input_kind,
        unit_kind=intent.unit_kind,
        tokenizer=intent.tokenizer,
        memory_budget_mb=intent.memory_budget_mb,
        conversation_partition=partition,
        ingest_batch_rows=intent.ingest_batch_rows,
        ingest_batch_bytes=intent.ingest_batch_bytes,
    )
    if isinstance(generation, TextTokenRandomGenerationConfig):
        return ResolvedTextTokenRandomRoute(**values)
    if isinstance(generation, EmpiricalRandomGenerationConfig):
        return ResolvedEmpiricalRandomRoute(**values)
    raise TypeError(f"unsupported generation configuration: {type(generation)!r}")


def _freeze_mapping(value: Mapping[Any, Any]) -> Mapping[Any, Any]:
    return MappingProxyType(
        {key: _freeze_value(item) for key, item in value.items()}
    )


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return _freeze_mapping(value)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_value(item) for item in value)
    if value is None or isinstance(value, (bool, int, float, str, Path, Enum)):
        return value
    raise TypeError(
        "profile settings contain unsupported mutable value: "
        f"{type(value).__name__}"
    )


def _validate_profile_slot(binding: ResolvedSlotBinding) -> None:
    if binding.slot is not PreparationSlot.PROFILE:
        raise ValueError("source route profile binding must fill the Profile Slot")
    if binding.contract_version != PROFILE_SLOT_CONTRACT_VERSION:
        raise ValueError(
            "source route Profile Slot binding uses an unsupported contract version"
        )


ResolvedPreparationRoute = (
    ResolvedSourceRoute
    | ResolvedTokenizerRandomRoute
    | ResolvedTextTokenRandomRoute
    | ResolvedEmpiricalRandomRoute
)


def route_profile_binding(
    route: ResolvedPreparationRoute,
) -> ResolvedSlotBinding | None:
    return getattr(route, "profile", None)


def bind_resolved_tokenizer(
    route: ResolvedPreparationRoute, tokenizer: object | None
) -> ResolvedPreparationRoute:
    profile_binding = route_profile_binding(route)
    tokenizer_required = route.kind is not PreparationRouteKind.SOURCE or (
        profile_binding is not None
        and profile_binding.definition.capabilities.tokenizer_required
    )
    if tokenizer_required and tokenizer is None:
        raise ValueError(f"{route.kind.value} preparation requires a resolved tokenizer")
    return replace(route, tokenizer=tokenizer)


def preparation_binding(route: ResolvedPreparationRoute) -> PreparationBinding | None:
    binding = route_profile_binding(route)
    if binding is None:
        return None
    return PreparationBinding(
        binding.slot.value,
        binding.contract_version,
        binding.definition.name,
        binding.definition.version,
        binding.settings,
    )


__all__ = [
    "PROFILE_SLOT_CONTRACT_VERSION", "PreparationBinding", "PreparationRouteKind", "PreparationSlot",
    "ResolvedEmpiricalRandomRoute",
    "ResolvedPreparationRoute",
    "ResolvedSlotBinding", "ResolvedSourceRoute", "ResolvedTextTokenRandomRoute",
    "ResolvedTokenizerRandomRoute", "resolve_preparation_route", "resolve_profile_binding",
    "preparation_binding", "route_profile_binding",
    "resolve_source_route",
]
