from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

from perf_benchmark.corpus import InputKind
from perf_benchmark.plugins.host.contracts import DatasetProvider


class PreparationRouteKind(str, Enum):
    SOURCE = "source"
    TOKENIZER_RANDOM = "tokenizer-random"
    TEXT_TOKEN_RANDOM = "text-token-random"
    EMPIRICAL_RANDOM = "empirical-random"


@dataclass(frozen=True, slots=True)
class ResolvedSourceRoute:
    dataset: DatasetProvider
    kind: PreparationRouteKind = PreparationRouteKind.SOURCE
    source_locator: str | None = None
    format: str | None = None
    split: str = "train"
    input_kind: InputKind = InputKind.CHAT
    unit_kind: str = "independent"
    tokenizer: object | None = None
    memory_budget_mb: int = 512

    def __post_init__(self) -> None:
        _validate_source_provider(self.dataset)


@dataclass(frozen=True, slots=True)
class ResolvedTokenizerRandomRoute:
    dataset: DatasetProvider
    generation: object
    input_kind: InputKind
    unit_kind: str
    tokenizer: object
    memory_budget_mb: int = 512
    kind: PreparationRouteKind = PreparationRouteKind.TOKENIZER_RANDOM


@dataclass(frozen=True, slots=True)
class ResolvedTextTokenRandomRoute:
    dataset: DatasetProvider
    source_locator: str
    generation: object
    input_kind: InputKind
    unit_kind: str
    tokenizer: object
    format: str | None = None
    split: str = "train"
    memory_budget_mb: int = 512
    kind: PreparationRouteKind = PreparationRouteKind.TEXT_TOKEN_RANDOM

    def __post_init__(self) -> None:
        _validate_source_provider(self.dataset)


@dataclass(frozen=True, slots=True)
class ResolvedEmpiricalRandomRoute:
    dataset: DatasetProvider
    source_locator: str
    generation: object
    input_kind: InputKind
    unit_kind: str
    tokenizer: object
    format: str | None = None
    split: str = "train"
    memory_budget_mb: int = 512
    kind: PreparationRouteKind = PreparationRouteKind.EMPIRICAL_RANDOM

    def __post_init__(self) -> None:
        _validate_source_provider(self.dataset)


def resolve_source_route(*, dataset: DatasetProvider) -> ResolvedSourceRoute:
    capabilities = _validate_source_provider(dataset)
    if len(capabilities.input_kinds) != 1:
        raise ValueError("source-backed Dataset Provider must resolve one input kind")
    return ResolvedSourceRoute(dataset=dataset, input_kind=capabilities.input_kinds[0])


def resolve_preparation_route(intent, *, dataset_provider: DatasetProvider):
    from perf_benchmark.datasets.preparation.configuration import (
        EmpiricalRandomGenerationConfig,
        TextTokenRandomGenerationConfig,
        TokenizerRandomGenerationConfig,
    )

    generation = intent.generation
    if isinstance(generation, TokenizerRandomGenerationConfig) and not isinstance(
        generation, TextTokenRandomGenerationConfig
    ):
        if dataset_provider.create_normalizer is not None:
            raise ValueError("tokenizer-random preparation requires a source-free Dataset Provider")
        return ResolvedTokenizerRandomRoute(
            dataset=dataset_provider,
            generation=generation,
            input_kind=generation.input_kind,
            unit_kind=intent.unit_kind,
            tokenizer=intent.tokenizer,
            memory_budget_mb=intent.memory_budget_mb,
        )

    if intent.source_locator is None:
        raise ValueError("source-backed preparation requires a Dataset Resource Locator")
    capabilities = _validate_source_provider(dataset_provider)
    if intent.unit_kind not in capabilities.unit_kinds:
        raise ValueError(
            f"Dataset Provider does not support {intent.unit_kind!r} workload units"
        )
    if generation is None:
        if len(capabilities.input_kinds) != 1:
            raise ValueError("source-backed Dataset Provider must resolve one input kind")
        return ResolvedSourceRoute(
            dataset_provider,
            source_locator=intent.source_locator,
            format=intent.format,
            split=intent.split,
            input_kind=capabilities.input_kinds[0],
            unit_kind=intent.unit_kind,
            tokenizer=intent.tokenizer,
            memory_budget_mb=intent.memory_budget_mb,
        )
    values = dict(
        dataset=dataset_provider,
        source_locator=intent.source_locator,
        format=intent.format,
        split=intent.split,
        generation=generation,
        input_kind=generation.input_kind,
        unit_kind=intent.unit_kind,
        tokenizer=intent.tokenizer,
        memory_budget_mb=intent.memory_budget_mb,
    )
    if isinstance(generation, TextTokenRandomGenerationConfig):
        return ResolvedTextTokenRandomRoute(**values)
    if isinstance(generation, EmpiricalRandomGenerationConfig):
        return ResolvedEmpiricalRandomRoute(**values)
    raise TypeError(f"unsupported generation configuration: {type(generation)!r}")


def bind_resolved_tokenizer(
    route: ResolvedPreparationRoute, tokenizer: object | None
) -> ResolvedPreparationRoute:
    capabilities = route.dataset.capabilities
    tokenizer_required = route.kind is not PreparationRouteKind.SOURCE or (
        capabilities is not None and capabilities.tokenizer_required
    )
    if tokenizer_required and tokenizer is None:
        raise ValueError(f"{route.kind.value} preparation requires a resolved tokenizer")
    return replace(route, tokenizer=tokenizer)


def _validate_source_provider(dataset: DatasetProvider):
    if dataset.capabilities is None or dataset.create_normalizer is None:
        raise ValueError("source-backed preparation requires a normalizing Dataset Provider")
    return dataset.capabilities


ResolvedPreparationRoute = (
    ResolvedSourceRoute
    | ResolvedTokenizerRandomRoute
    | ResolvedTextTokenRandomRoute
    | ResolvedEmpiricalRandomRoute
)


__all__ = [
    "PreparationRouteKind",
    "ResolvedEmpiricalRandomRoute",
    "ResolvedPreparationRoute",
    "ResolvedSourceRoute",
    "ResolvedTextTokenRandomRoute",
    "ResolvedTokenizerRandomRoute",
    "bind_resolved_tokenizer",
    "resolve_preparation_route",
    "resolve_source_route",
]
