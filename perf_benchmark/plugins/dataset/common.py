"""Shared strict configuration and factory helpers for Dataset Plugins."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from perf_benchmark.config.models import DatasetConfig, GenerationConfig, TokenizerConfig
from perf_benchmark.core.models import CachePolicy
from perf_benchmark.datasets.presets import expand_dataset_preset
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class DatasetPluginConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: Path | str | None = None
    preset: str | None = None
    profile: str | None = None
    profile_settings: dict[str, Any] = Field(default_factory=dict)
    generation: GenerationConfig | None = None
    tokenizer: TokenizerConfig | None = None
    work_dir: Path | str | None = None
    memory_budget_mb: int = Field(default=512, gt=0)
    prefetch_units: int = Field(default=256, gt=0)
    prefetch_mb: int | float = Field(default=64, gt=0)
    cache_policy: CachePolicy = CachePolicy.REUSE
    media_max_item_bytes: int = Field(default=32 * 1024 * 1024, gt=0)
    media_max_aggregate_bytes: int = Field(default=256 * 1024 * 1024, gt=0)
    media_max_items: int = Field(default=4096, gt=0)
    media_max_items_per_request: int = Field(default=32, gt=0)

    @field_validator("preset")
    @classmethod
    def validate_preset(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not value.strip():
            raise ValueError("dataset preset must not be empty")
        expand_dataset_preset(value, None, None)
        return value


def dataset_config(
    config: DatasetPluginConfig,
    context: DefinitionCompileContext,
    *,
    format: str = "jsonl",
) -> DatasetConfig:
    path, profile = config.path, config.profile
    if config.preset is not None:
        path, profile = expand_dataset_preset(config.preset, path, profile)
    if profile is not None:
        resolve_profile_binding(profile, config.profile_settings)
    work_dir = config.work_dir
    if work_dir is None:
        work_dir = context.fact_store_database.parent / "prepared"
    return DatasetConfig(
        path=path,
        format=format if path is not None else None,
        preset=config.preset,
        profile=profile,
        profile_settings=config.profile_settings,
        generation=config.generation,
        tokenizer=config.tokenizer,
        work_dir=work_dir,
        memory_budget_mb=config.memory_budget_mb,
        prefetch_units=config.prefetch_units,
        prefetch_mb=config.prefetch_mb,
        cache_policy=config.cache_policy,
        media_max_item_bytes=config.media_max_item_bytes,
        media_max_aggregate_bytes=config.media_max_aggregate_bytes,
        media_max_items=config.media_max_items,
        media_max_items_per_request=config.media_max_items_per_request,
    )
