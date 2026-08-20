"""Shared strict configuration and factory helpers for official Dataset Plugins."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.config.models import DatasetConfig, TokenizerConfig
from perf_benchmark.core.models import CachePolicy
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class DatasetPluginConfig(BaseModel):
    """Strict bounded Dataset Activation shared by official source identities."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: Path | str
    profile: str
    profile_settings: dict[str, Any] = Field(default_factory=dict)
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


def validate_profile(config: DatasetPluginConfig, *, expected: str | None = None) -> None:
    """Validate Profile identity/settings before any source or provider I/O."""

    if expected is not None and config.profile != expected:
        raise ValueError(
            f"Dataset Plugin requires Profile {expected!r}; got {config.profile!r}"
        )
    # ProfileCatalog discovery and settings validation are local metadata operations.  The
    # DatasetPreparer performs source loading later, after this strict boundary has frozen.
    resolve_profile_binding(config.profile, config.profile_settings)


def dataset_config(
    config: DatasetPluginConfig,
    context: DefinitionCompileContext,
    *,
    format: str = "jsonl",
) -> DatasetConfig:
    validate_profile(config)
    work_dir = config.work_dir
    if work_dir is None:
        work_dir = context.fact_store_database.parent / "prepared"
    return DatasetConfig(
        path=config.path,
        format=format,
        profile=config.profile,
        profile_settings=config.profile_settings,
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


__all__ = ["DatasetPluginConfig", "dataset_config", "validate_profile"]
