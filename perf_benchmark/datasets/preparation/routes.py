from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from perf_benchmark.datasets.preparation.loaders import (
    LoaderCatalog,
    LoaderDefinition,
)
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCatalog,
    ProfileDefinition,
)


class PreparationRouteKind(str, Enum):
    SOURCE = "source"
    TOKENIZER_RANDOM = "tokenizer-random"
    TEXT_TOKEN_RANDOM = "text-token-random"
    EMPIRICAL_RANDOM = "empirical-random"


class PreparationSlot(str, Enum):
    LOADER = "loader"
    PROFILE = "profile"


@dataclass(frozen=True, slots=True)
class ResolvedSlotBinding:
    slot: PreparationSlot
    contract_version: str
    definition: LoaderDefinition | ProfileDefinition
    settings: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.contract_version:
            raise ValueError("slot contract version must not be empty")
        object.__setattr__(self, "settings", MappingProxyType(dict(self.settings)))


@dataclass(frozen=True, slots=True)
class ResolvedSourceRoute:
    loader: ResolvedSlotBinding
    profile: ResolvedSlotBinding
    kind: PreparationRouteKind = PreparationRouteKind.SOURCE

    def __post_init__(self) -> None:
        if self.loader.slot is not PreparationSlot.LOADER:
            raise ValueError("source route loader binding must fill the Loader Slot")
        if self.profile.slot is not PreparationSlot.PROFILE:
            raise ValueError("source route profile binding must fill the Profile Slot")


def resolve_source_route(
    *,
    loader: str,
    profile: str,
    loader_settings: Mapping[str, Any] | None = None,
    profile_settings: Mapping[str, Any] | None = None,
    loader_catalog: LoaderCatalog | None = None,
    profile_catalog: ProfileCatalog | None = None,
) -> ResolvedSourceRoute:
    loaders = loader_catalog or LoaderCatalog.discover()
    profiles = profile_catalog or ProfileCatalog.discover()
    return ResolvedSourceRoute(
        loader=ResolvedSlotBinding(
            PreparationSlot.LOADER,
            "dataset-loader-v1",
            loaders.resolve(loader),
            loader_settings or {},
        ),
        profile=ResolvedSlotBinding(
            PreparationSlot.PROFILE,
            "dataset-profile-v1",
            profiles.resolve(profile),
            profile_settings or {},
        ),
    )


__all__ = [
    "PreparationRouteKind", "PreparationSlot", "ResolvedSlotBinding", "ResolvedSourceRoute",
    "resolve_source_route",
]
