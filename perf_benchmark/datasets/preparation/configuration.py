from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    field_validator,
    model_validator,
)

from perf_benchmark.datasets.preparation import CanonicalInputKind
from perf_benchmark.scheduling.distributions import IntegerDistributionConfig


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GenerationConfigBase(StrictModel):
    input_kind: CanonicalInputKind
    count: PositiveInt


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
    analysis_artifact: Path | None = None


GenerationConfig = Annotated[
    TokenizerRandomGenerationConfig
    | TextTokenRandomGenerationConfig
    | EmpiricalRandomGenerationConfig,
    Field(discriminator="kind"),
]


class DatasetPreparationConfig(StrictModel):
    path: str | Path | None = None
    format: Literal["json", "jsonl", "csv", "xlsx", "parquet", "arrow"] | None = None
    profile: str | None = None
    profile_settings: dict[str, Any] = Field(default_factory=dict)
    split: str = "train"
    tokenizer: Path | None = None
    generation: GenerationConfig | None = None
    unit_kind: Literal["independent", "session"]
    work_dir: Path
    memory_budget_mb: PositiveInt = 512
    cache_policy: Literal["reuse", "run-scoped"] = "reuse"

    @field_validator("profile")
    @classmethod
    def reject_automatic_profile(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("dataset.profile must not be empty")
        if value == "auto":
            raise ValueError("automatic Profile resolution is retired; configure dataset.profile")
        return value

    @field_validator("split")
    @classmethod
    def validate_split(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("dataset.split must not be empty")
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
            if self.format is not None:
                raise ValueError("tokenizer-random forbids dataset.format")
            if self.profile is not None or self.profile_settings:
                raise ValueError("tokenizer-random forbids Profile bindings")
        else:
            if self.generation is not None and self.path is None:
                raise ValueError(f"{self.generation.kind} requires dataset.path")
            if self.profile is None:
                raise ValueError("dataset.profile is required for source-backed preparation")
        return self


@dataclass(frozen=True, slots=True)
class DatasetPreparationIntent:
    source_locator: str | None
    format: str | None
    profile: str | None
    profile_settings: Mapping[str, Any]
    split: str
    tokenizer: Path | None
    generation: GenerationConfig | None
    unit_kind: str
    work_dir: Path
    memory_budget_mb: int
    cache_policy: str


def derive_preparation_intent(config: DatasetPreparationConfig) -> DatasetPreparationIntent:
    return DatasetPreparationIntent(
        source_locator=None if config.path is None else str(config.path),
        format=config.format,
        profile=config.profile,
        profile_settings=dict(config.profile_settings),
        split=config.split,
        tokenizer=None if config.tokenizer is None else config.tokenizer.resolve(),
        generation=config.generation,
        unit_kind=config.unit_kind,
        work_dir=config.work_dir.resolve(),
        memory_budget_mb=config.memory_budget_mb,
        cache_policy=config.cache_policy,
    )


__all__ = [
    "DatasetPreparationConfig",
    "DatasetPreparationIntent", "EmpiricalRandomGenerationConfig",
    "GenerationConfig", "IntegerDistributionConfig", "TextTokenRandomGenerationConfig",
    "SessionGenerationConfig", "TokenizerRandomGenerationConfig",
    "derive_preparation_intent",
]
