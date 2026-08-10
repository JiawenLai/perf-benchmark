from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import toml

from perf_benchmark.config.models import DatasetStatsConfig, EffectiveConfig
from perf_benchmark.core.resource_locator import locate_resource


def load_effective_config(
    path: str | Path | None = None,
    *,
    overrides: Iterable[str] = (),
    direct_overrides: Mapping[str, Any] | Iterable[tuple[str, Any]] = (),
) -> EffectiveConfig:
    if path is None:
        data: dict[str, Any] = {}
        base = Path.cwd()
    else:
        config_path = Path(path).resolve()
        try:
            data = toml.load(config_path)
        except OSError as error:
            raise ValueError(str(error)) from error
        base = config_path.parent
    for override in overrides:
        _apply_override(data, override)
    items = direct_overrides.items() if isinstance(direct_overrides, Mapping) else direct_overrides
    for dotted_path, value in sorted(items, key=lambda item: item[0].count(".")):
        _apply_path(data, dotted_path, value)
    _reject_secret_config(data)
    _resolve_paths(data, base)
    return EffectiveConfig.model_validate(data)


def load_dataset_stats_config(
    path: str | Path,
    *,
    overrides: Iterable[str] = (),
    direct_overrides: Mapping[str, Any] | Iterable[tuple[str, Any]] = (),
) -> DatasetStatsConfig:
    config_path = Path(path).resolve()
    try:
        loaded = toml.load(config_path)
    except OSError as error:
        raise ValueError(str(error)) from error
    _reject_secret_config(loaded)
    data = {"seed": loaded.get("seed", 2024)}
    if "dataset" in loaded:
        data["dataset"] = loaded["dataset"]
    if isinstance(loaded.get("stats"), dict):
        data["unit_kind"] = loaded["stats"].get("unit_kind", "independent")
    items = direct_overrides.items() if isinstance(direct_overrides, Mapping) else direct_overrides
    return _apply_dataset_stats_values(data, config_path.parent, overrides, items)


def apply_dataset_stats_overrides(
    config: DatasetStatsConfig,
    *,
    overrides: Iterable[str],
    direct_overrides: Iterable[tuple[str, Any]],
) -> DatasetStatsConfig:
    data = config.model_dump(mode="python")
    return _apply_dataset_stats_values(data, Path.cwd(), overrides, direct_overrides)


def _apply_dataset_stats_values(
    data: dict[str, Any],
    base: Path,
    overrides: Iterable[str],
    direct_overrides: Iterable[tuple[str, Any]],
) -> DatasetStatsConfig:
    for override in overrides:
        path_name = override.split("=", 1)[0]
        if path_name.split(".", 1)[0] not in {"dataset", "unit_kind"}:
            raise ValueError("stats --set accepts only dataset.* or unit_kind")
        _apply_override(data, override)
    for dotted_path, value in sorted(direct_overrides, key=lambda item: item[0].count(".")):
        _apply_path(data, dotted_path, value)
    _resolve_paths(data, base)
    return DatasetStatsConfig.model_validate(data)


def _apply_override(data: dict[str, Any], expression: str) -> None:
    if "=" not in expression:
        raise ValueError(f"override must be path=value: {expression!r}")
    path, raw_value = expression.split("=", 1)
    keys = [item for item in path.split(".") if item]
    if not keys:
        raise ValueError(f"override path is empty: {expression!r}")
    value = parse_config_value(raw_value)
    _apply_path(data, path, value)


def parse_config_value(raw_value: str) -> Any:
    try:
        return toml.loads(f"value = {raw_value}")["value"]
    except (toml.TomlDecodeError, KeyError):
        try:
            return json.loads(raw_value)
        except (json.JSONDecodeError, TypeError):
            return raw_value


def _reject_secret_config(data: dict[str, Any]) -> None:
    target = data.get("target")
    if isinstance(target, dict) and "api_key" in target:
        raise ValueError(
            "secret configuration path target.api_key is not allowed; "
            "use PERF_TARGET_API_KEY"
        )
    secret_fields = {"host", "port", "user", "password", "database"}
    sinks = data.get("results", {}).get("sinks", ())
    if any(
        isinstance(sink, dict)
        and sink.get("kind") == "mysql"
        and secret_fields.intersection(sink)
        for sink in sinks
    ):
        raise ValueError(
            "MySQL connection fields are runtime-only; use PERF_MYSQL_* environment variables"
        )


def _apply_path(data: dict[str, Any], path: str, value: Any) -> None:
    target = data
    keys = [item for item in path.split(".") if item]
    if not keys:
        raise ValueError(f"override path is empty: {path!r}")
    for key in keys[:-1]:
        child = target.setdefault(key, {})
        if not isinstance(child, dict):
            raise ValueError(f"override path crosses a scalar at {key!r}")
        target = child
    target[keys[-1]] = value


def _resolve_paths(data: dict[str, Any], base: Path) -> None:
    dataset_path = data.get("dataset", {}).get("path")
    if dataset_path is not None:
        located = locate_resource(
            dataset_path,
            base_dir=base,
            resource_kind="dataset",
            require_local_exists=False,
        )
        data["dataset"]["path"] = (
            located.path if located.kind == "local" else located.resource_id
        )
    for section, key in (
        ("dataset", "work_dir"),
        ("results", "database"),
    ):
        value = data.get(section, {}).get(key)
        if value is not None:
            path = Path(value)
            data[section][key] = path if path.is_absolute() else base / path
    for exporter in data.get("results", {}).get("exporters", ()):
        if isinstance(exporter, dict) and exporter.get("output") is not None:
            path = Path(exporter["output"])
            exporter["output"] = path if path.is_absolute() else base / path
    tokenizer = data.get("dataset", {}).get("tokenizer")
    if isinstance(tokenizer, dict) and tokenizer.get("path") is not None:
        path = Path(tokenizer["path"])
        tokenizer["path"] = path if path.is_absolute() else base / path
