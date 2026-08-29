"""Shared strict configuration and factory helpers for Dataset Plugins."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, create_model

from perf_benchmark.config.models import DatasetConfig, GenerationConfig, TokenizerConfig
from perf_benchmark.core.models import CachePolicy
from perf_benchmark.datasets.preparation.routes import resolve_profile_binding
from perf_benchmark.plugins.catalog import PluginDescriptor, frozen_catalog
from perf_benchmark.plugins.contracts import DefinitionCompileContext


class DatasetResourceBounds(BaseModel):
    """Shared memory, prefetch, cache, and media bounds for Dataset Activations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    work_dir: Path | str | None = None
    memory_budget_mb: int = Field(default=512, gt=0)
    prefetch_units: int = Field(default=256, gt=0)
    prefetch_mb: int | float = Field(default=64, gt=0)
    cache_policy: CachePolicy = CachePolicy.REUSE
    media_max_item_bytes: int = Field(default=32 * 1024 * 1024, gt=0)
    media_max_aggregate_bytes: int = Field(default=256 * 1024 * 1024, gt=0)
    media_max_items: int = Field(default=4096, gt=0)
    media_max_items_per_request: int = Field(default=32, gt=0)


class SourceDatasetPluginConfig(DatasetResourceBounds):
    """Source-backed Dataset Activation: path + optional Hub split (no format/profile)."""

    path: Path | str
    split: str = "train"
    tokenizer: TokenizerConfig | None = None


class GeneratedDatasetPluginConfig(DatasetResourceBounds):
    """Source-free generation Activation: no path and no Profile."""

    generation: GenerationConfig
    tokenizer: TokenizerConfig | None = None


# Backward-compatible alias for migration-era imports.
DatasetPluginConfig = SourceDatasetPluginConfig


def _work_dir(config: DatasetResourceBounds, context: DefinitionCompileContext) -> Path | str:
    if config.work_dir is not None:
        return config.work_dir
    return context.fact_store_database.parent / "prepared"


def _bounds_kwargs(config: DatasetResourceBounds) -> dict[str, Any]:
    return {
        "memory_budget_mb": config.memory_budget_mb,
        "prefetch_units": config.prefetch_units,
        "prefetch_mb": config.prefetch_mb,
        "cache_policy": config.cache_policy,
        "media_max_item_bytes": config.media_max_item_bytes,
        "media_max_aggregate_bytes": config.media_max_aggregate_bytes,
        "media_max_items": config.media_max_items,
        "media_max_items_per_request": config.media_max_items_per_request,
    }


def source_dataset_config(
    config: SourceDatasetPluginConfig,
    context: DefinitionCompileContext,
    *,
    profile: str,
    profile_settings: Mapping[str, Any] | None = None,
) -> DatasetConfig:
    settings = dict(profile_settings or {})
    resolve_profile_binding(profile, settings)
    plugin = dataset_profile_used_as_locator(config.path)
    if plugin is not None:
        raise ValueError(
            f"dataset path {str(config.path)!r} is Dataset Profile {profile} "
            f"(plugin {plugin}), not a source locator. "
            "Set path to a file, directory, or Hub id such as openai/gsm8k."
        )
    return DatasetConfig(
        path=config.path,
        format=None,
        profile=profile,
        profile_settings=settings,
        split=config.split,
        generation=None,
        tokenizer=getattr(config, "tokenizer", None),
        work_dir=_work_dir(config, context),
        **_bounds_kwargs(config),
    )


def generated_dataset_config(
    config: GeneratedDatasetPluginConfig,
    context: DefinitionCompileContext,
) -> DatasetConfig:
    return DatasetConfig(
        path=None,
        format=None,
        profile=None,
        profile_settings={},
        split="train",
        generation=config.generation,
        tokenizer=config.tokenizer,
        work_dir=_work_dir(config, context),
        **_bounds_kwargs(config),
    )


def settings_from_config(config: BaseModel) -> dict[str, Any]:
    settings = getattr(config, "settings", None)
    if settings is None:
        return {}
    if isinstance(settings, BaseModel):
        return settings.model_dump(mode="python")
    if isinstance(settings, Mapping):
        return dict(settings)
    raise TypeError("dataset settings must be a mapping")


def source_config_schema(
    profile: str,
    settings_model: type[BaseModel],
) -> type[BaseModel]:
    """Build a strict Activation schema for one Profile-bound Dataset Plugin."""

    safe = "".join(ch if ch.isalnum() else "_" for ch in profile).title().replace("_", "")
    name = f"{safe}DatasetPluginConfig"
    if not settings_model.model_fields:
        return create_model(name, __base__=SourceDatasetPluginConfig)
    return create_model(
        name,
        __base__=SourceDatasetPluginConfig,
        settings=(settings_model, ...),
    )


class BoundSourceDatasetFactory:
    """Compile Activation config into DatasetConfig with a frozen Profile identity."""

    def __init__(self, profile: str) -> None:
        self.profile = profile

    def __call__(
        self,
        config: SourceDatasetPluginConfig,
        context: DefinitionCompileContext,
    ) -> DatasetConfig:
        return source_dataset_config(
            config,
            context,
            profile=self.profile,
            profile_settings=settings_from_config(config),
        )


def dataset_plugin_for_alias(alias: str) -> str | None:
    """Resolve a typed name to an installed Dataset Plugin (plugin id or bound Profile)."""

    text = alias.strip().casefold()
    if not text:
        return None
    catalog = frozen_catalog()
    for item in catalog.installed():
        if "dataset" not in tuple(item.get("provides") or ()):
            continue
        plugin = str(item["plugin"])
        names = {plugin.casefold()}
        profile = catalog.resolve(plugin).capabilities.get("dataset", {}).get("profile")
        if profile:
            names.add(str(profile).casefold())
        if text in names:
            return plugin
    return None


def dataset_profile_used_as_locator(locator: str | Path) -> str | None:
    """Return the Dataset Plugin if `locator` is a Profile/plugin id, not a source path.

    Bare names such as ``openqa`` are Plugin identities. Hub locators (``openai/gsm8k``)
    and files (``data/openqa.jsonl``) are real sources.
    """

    text = str(locator).strip()
    if not text:
        return None
    normalized = text.replace("\\", "/")
    if "://" in normalized or normalized.startswith(("hf:", "huggingface:", "modelscope:")):
        return None
    path = Path(text)
    if path.suffix:
        return None
    if path.is_absolute():
        return dataset_plugin_for_alias(path.name)
    parts = [item for item in path.parts if item not in {".", ""}]
    if len(parts) != 1:
        return None
    return dataset_plugin_for_alias(parts[0])


def source_dataset_descriptor(
    *,
    plugin: str,
    profile: str,
    settings_model: type[BaseModel],
    source: str,
    version: str = "1",
) -> PluginDescriptor:
    schema = source_config_schema(profile, settings_model)
    return PluginDescriptor(
        plugin=plugin,
        version=version,
        scope="run",
        config_schema=schema,
        provides=("dataset",),
        factory=BoundSourceDatasetFactory(profile),
        source=source,
    )


__all__ = [
    "BoundSourceDatasetFactory",
    "DatasetPluginConfig",
    "DatasetResourceBounds",
    "GeneratedDatasetPluginConfig",
    "SourceDatasetPluginConfig",
    "dataset_plugin_for_alias",
    "dataset_profile_used_as_locator",
    "generated_dataset_config",
    "settings_from_config",
    "source_config_schema",
    "source_dataset_config",
    "source_dataset_descriptor",
]
