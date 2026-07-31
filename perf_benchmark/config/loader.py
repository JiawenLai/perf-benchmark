from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import toml

from perf_benchmark.config.models import EffectiveConfig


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
    _resolve_paths(data, base)
    return EffectiveConfig.model_validate(data)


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
    for section, key in (
        ("dataset", "path"),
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
    if isinstance(tokenizer, dict) and tokenizer.get("kind") == "local":
        path = Path(tokenizer["path"])
        tokenizer["path"] = path if path.is_absolute() else base / path
