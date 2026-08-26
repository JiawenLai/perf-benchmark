"""Chassis-owned Dataset Preset catalog.

A Preset is compile-time configuration sugar, not a Plugin, Profile, or Prepared Dataset.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.datasets.recipes.catalog import DATASET_RECIPES


@dataclass(frozen=True, slots=True)
class DatasetPreset:
    """Named default binding of an optional locator and one Profile identity."""

    name: str
    profile: str
    path: str | None = None


def built_in_dataset_presets() -> tuple[DatasetPreset, ...]:
    return tuple(
        DatasetPreset(name=name, profile=spec.name) for name, spec in DATASET_RECIPES.items()
    )


def resolve_dataset_preset(name: str) -> DatasetPreset:
    try:
        return next(item for item in built_in_dataset_presets() if item.name == name)
    except StopIteration as exc:
        raise ValueError(f"unknown Dataset Preset {name!r}") from exc


def expand_dataset_preset(
    name: str,
    path: Path | str | None,
    profile: str | None,
) -> tuple[Path | str | None, str | None]:
    """Fill omitted path and profile. Explicit values win."""

    preset = resolve_dataset_preset(name)
    return (
        path if path is not None else preset.path,
        profile if profile is not None else preset.profile,
    )


__all__ = [
    "DatasetPreset",
    "built_in_dataset_presets",
    "expand_dataset_preset",
    "resolve_dataset_preset",
]
