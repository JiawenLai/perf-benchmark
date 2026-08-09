from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    StrictInt,
    field_validator,
    model_validator,
)

from perf_benchmark.datasets.preparation import CanonicalInputKind


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ConstantIntegerDistribution(StrictModel):
    kind: Literal["constant"] = "constant"
    value: PositiveInt


class UniformIntegerDistribution(StrictModel):
    kind: Literal["uniform"] = "uniform"
    minimum: PositiveInt
    maximum: PositiveInt

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.maximum < self.minimum:
            raise ValueError("distribution maximum must not be below minimum")
        return self


class NormalIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["normal"] = "normal"
    mean: float
    standard_deviation: PositiveFloat


class LognormalIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["lognormal"] = "lognormal"
    mean: float
    sigma: PositiveFloat


class PoissonIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["poisson"] = "poisson"
    rate: PositiveFloat


class ZipfIntegerDistribution(UniformIntegerDistribution):
    kind: Literal["zipf"] = "zipf"
    alpha: PositiveFloat


class WeightedIntegerValue(StrictModel):
    value: PositiveInt
    weight: PositiveFloat


class WeightedIntegerDistribution(StrictModel):
    kind: Literal["weighted"] = "weighted"
    values: tuple[WeightedIntegerValue, ...]

    @field_validator("values")
    @classmethod
    def require_values(cls, value):
        if not value:
            raise ValueError("weighted distribution values must not be empty")
        return value


class BoundedMixtureIntegerDistribution(StrictModel):
    """A bounded weighted mixture of integer values.

    Mixtures deliberately stay flat at the public configuration boundary.  Nested
    distributions would make route intent difficult to validate and are not needed
    to express the workload distributions supported by the chassis.
    """

    kind: Literal["mixture"] = "mixture"
    minimum: PositiveInt
    maximum: PositiveInt
    values: tuple[WeightedIntegerValue, ...] | None = None
    components: tuple[WeightedIntegerValue, ...] | None = None

    @model_validator(mode="after")
    def validate_bounds_and_values(self):
        if self.maximum < self.minimum:
            raise ValueError("distribution maximum must not be below minimum")
        values = self.values or self.components
        if not values:
            raise ValueError("mixture values must not be empty")
        object.__setattr__(self, "values", values)
        if any(item.value < self.minimum or item.value > self.maximum for item in values):
            raise ValueError("mixture values must fall within the configured bounds")
        return self


IntegerDistributionConfig = Annotated[
    ConstantIntegerDistribution
    | UniformIntegerDistribution
    | NormalIntegerDistribution
    | LognormalIntegerDistribution
    | PoissonIntegerDistribution
    | ZipfIntegerDistribution
    | WeightedIntegerDistribution
    | BoundedMixtureIntegerDistribution,
    Field(discriminator="kind"),
]


class GenerationConfigBase(StrictModel):
    input_kind: CanonicalInputKind
    count: PositiveInt
    seed: StrictInt = 2024


class SessionGenerationConfig(StrictModel):
    turns: IntegerDistributionConfig
    think_time_seconds: float = 0

    @field_validator("think_time_seconds")
    @classmethod
    def require_non_negative_think_time(cls, value):
        if value < 0:
            raise ValueError("session think time must not be negative")
        return value


class TokenizerRandomGenerationConfig(GenerationConfigBase):
    kind: Literal["tokenizer-random"] = "tokenizer-random"
    input_tokens: IntegerDistributionConfig
    requested_output_tokens: IntegerDistributionConfig | None = None
    session: SessionGenerationConfig | None = None

    @model_validator(mode="after")
    def validate_output_control(self):
        generative = self.input_kind in {
            CanonicalInputKind.CHAT,
            CanonicalInputKind.COMPLETION,
        }
        if generative and self.requested_output_tokens is None:
            raise ValueError("chat and completion generation require requested_output_tokens")
        if not generative and self.requested_output_tokens is not None:
            raise ValueError("embedding and rerank generation forbid requested_output_tokens")
        if self.input_kind is CanonicalInputKind.AUDIO:
            raise ValueError("token-based generation does not support audio input")
        return self


class TextTokenRandomGenerationConfig(TokenizerRandomGenerationConfig):
    kind: Literal["text-token-random"] = "text-token-random"


class EmpiricalRandomGenerationConfig(GenerationConfigBase):
    kind: Literal["empirical-random"] = "empirical-random"
    sample_limit: Annotated[int, Field(gt=0, le=4096)] = 512
    max_turns: Annotated[int, Field(gt=0, le=128)] = 32


GenerationConfig = Annotated[
    TokenizerRandomGenerationConfig
    | TextTokenRandomGenerationConfig
    | EmpiricalRandomGenerationConfig,
    Field(discriminator="kind"),
]


class ConversationKeyPartitionConfig(StrictModel):
    kind: Literal["conversation-key"] = "conversation-key"


class UserIdleGapPartitionConfig(StrictModel):
    kind: Literal["user-idle-gap"] = "user-idle-gap"
    idle_gap_seconds: PositiveFloat


ConversationPartitionConfig = Annotated[
    ConversationKeyPartitionConfig | UserIdleGapPartitionConfig,
    Field(discriminator="kind"),
]


class DatasetPreparationConfig(StrictModel):
    path: str | Path | None = None
    profile: str | None = None
    profile_settings: dict[str, Any] = Field(default_factory=dict)
    tokenizer: Path | None = None
    generation: GenerationConfig | None = None
    unit_kind: Literal["independent", "session"]
    conversation_partition: ConversationPartitionConfig | None = None
    work_dir: Path
    memory_budget_mb: PositiveInt = 512
    ingest_batch_rows: PositiveInt = 500
    ingest_batch_bytes: PositiveInt = 12 * 1024 * 1024
    cache_policy: Literal["reuse", "run-scoped"] = "reuse"

    @field_validator("profile")
    @classmethod
    def reject_automatic_profile(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("dataset.profile must not be empty")
        if value == "auto":
            raise ValueError("automatic Profile resolution is retired; configure dataset.profile")
        return value

    @model_validator(mode="before")
    @classmethod
    def migration_and_path_validation(cls, value):
        if not isinstance(value, Mapping):
            return value
        for retired in ("normalizer", "adapter", "builder"):
            if retired in value:
                raise ValueError(
                    f"dataset.{retired} is retired; configure dataset.profile instead"
                )
        generation = value.get("generation")
        if isinstance(generation, Mapping):
            replacements = {
                "explicit-synthetic": "tokenizer-random",
                "token-corpus": "text-token-random",
                "empirical": "empirical-random",
            }
            kind = generation.get("kind")
            if kind in replacements:
                raise ValueError(
                    f"dataset.generation.kind {kind!r} is retired; use {replacements[kind]!r}"
                )
        if isinstance(value.get("path"), str) and not value["path"].strip():
            raise ValueError("dataset.path must not be empty")
        return value

    @model_validator(mode="after")
    def validate_route_shape(self):
        if self.generation is None and self.path is None:
            raise ValueError("dataset.path or dataset.generation is required")
        if isinstance(self.generation, TokenizerRandomGenerationConfig) and not isinstance(
            self.generation, TextTokenRandomGenerationConfig
        ):
            if self.path is not None:
                raise ValueError("tokenizer-random forbids dataset.path")
            if self.profile is not None or self.profile_settings:
                raise ValueError("tokenizer-random forbids Profile bindings")
        else:
            if self.generation is not None and self.path is None:
                raise ValueError(f"{self.generation.kind} requires dataset.path")
            if self.profile is None:
                raise ValueError("dataset.profile is required for source-backed preparation")
        if self.generation is not None and self.tokenizer is None:
            raise ValueError(f"{self.generation.kind} requires dataset.tokenizer")
        generated_sessions = (
            isinstance(self.generation, TokenizerRandomGenerationConfig)
            and self.generation.session is not None
        )
        if self.unit_kind == "independent" and self.conversation_partition is not None:
            raise ValueError("independent workloads forbid dataset.conversation_partition")
        if self.unit_kind == "session" and not generated_sessions:
            if self.conversation_partition is None:
                raise ValueError(
                    "source Session workloads require dataset.conversation_partition"
                )
        elif generated_sessions and self.conversation_partition is not None:
            raise ValueError("generated Sessions forbid dataset.conversation_partition")
        return self


@dataclass(frozen=True, slots=True)
class DatasetPreparationIntent:
    source_locator: str | None
    profile: str | None
    profile_settings: Mapping[str, Any]
    tokenizer: Path | None
    generation: GenerationConfig | None
    unit_kind: str
    conversation_partition: ConversationPartitionConfig | None
    work_dir: Path
    memory_budget_mb: int
    ingest_batch_rows: int
    ingest_batch_bytes: int
    cache_policy: str


def derive_preparation_intent(config: DatasetPreparationConfig) -> DatasetPreparationIntent:
    return DatasetPreparationIntent(
        source_locator=None if config.path is None else str(config.path),
        profile=config.profile,
        profile_settings=dict(config.profile_settings),
        tokenizer=None if config.tokenizer is None else config.tokenizer.resolve(),
        generation=config.generation,
        unit_kind=config.unit_kind,
        conversation_partition=config.conversation_partition,
        work_dir=config.work_dir.resolve(),
        memory_budget_mb=config.memory_budget_mb,
        ingest_batch_rows=config.ingest_batch_rows,
        ingest_batch_bytes=config.ingest_batch_bytes,
        cache_policy=config.cache_policy,
    )


__all__ = [
    "ConversationKeyPartitionConfig", "ConversationPartitionConfig", "DatasetPreparationConfig",
    "DatasetPreparationIntent", "EmpiricalRandomGenerationConfig",
    "GenerationConfig", "IntegerDistributionConfig", "TextTokenRandomGenerationConfig",
    "BoundedMixtureIntegerDistribution",
    "SessionGenerationConfig", "TokenizerRandomGenerationConfig", "UserIdleGapPartitionConfig",
    "derive_preparation_intent",
]
