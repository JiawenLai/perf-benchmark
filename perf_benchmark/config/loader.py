from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import toml

from perf_benchmark.config.legacy import LegacyConfigTranslator
from perf_benchmark.config.models import EffectiveConfig


def load_effective_config(
    path: str | Path,
    *,
    overrides: Iterable[str] = (),
) -> EffectiveConfig:
    config_path = Path(path).resolve()
    try:
        data = toml.load(config_path)
    except OSError as error:
        raise ValueError(str(error)) from error
    for override in overrides:
        _apply_override(data, override)
    if "api" in data and "benchmark" in data:
        return LegacyConfigTranslator(config_path.parent).translate(data)
    _resolve_paths(data, config_path.parent)
    return EffectiveConfig.model_validate(data)


def _apply_override(data: dict[str, Any], expression: str) -> None:
    if "=" not in expression:
        raise ValueError(f"override must be path=value: {expression!r}")
    path, raw_value = expression.split("=", 1)
    keys = [item for item in path.split(".") if item]
    if not keys:
        raise ValueError(f"override path is empty: {expression!r}")
    try:
        value = toml.loads(f"value = {raw_value}")["value"]
    except (toml.TomlDecodeError, KeyError):
        value = raw_value
    target = data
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
        ("output", "result_db"),
    ):
        value = data.get(section, {}).get(key)
        if value is not None:
            path = Path(value)
            data[section][key] = path if path.is_absolute() else base / path
