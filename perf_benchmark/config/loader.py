from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from perf_benchmark.config.models import DatasetStatsConfig, EffectiveConfig
from perf_benchmark.config.benchmark_definition import compile_mapping
from perf_benchmark.config.direct_cli import apply_direct_overrides
from perf_benchmark.core.resource_locator import locate_resource


def load_definition_document(
    path: str | Path | None = None,
    *,
    overrides: Iterable[str] = (),
    direct_overrides: Mapping[str, Any] | Iterable[tuple[str, Any]] = (),
) -> dict[str, Any]:
    """Compile Configuration Sources into a YAML-isomorphic Benchmark Definition mapping."""

    if path is None:
        data: dict[str, Any] = {}
        base = Path.cwd()
    else:
        config_path = Path(path).resolve()
        data = _load_yaml_mapping(config_path)
        base = config_path.parent
    for override in overrides:
        _apply_override(data, override)
    items = direct_overrides.items() if isinstance(direct_overrides, Mapping) else direct_overrides
    apply_direct_overrides(
        data,
        items,
        apply_path=lambda dotted_path, value: _apply_path(
            data, dotted_path, value, allow_plugin_identity=True
        ),
        default_selection=path is None,
    )
    _reject_secret_config(data)
    _resolve_paths(data, base)
    return data


def load_effective_config(
    path: str | Path | None = None,
    *,
    overrides: Iterable[str] = (),
    direct_overrides: Mapping[str, Any] | Iterable[tuple[str, Any]] = (),
) -> EffectiveConfig:
    data = load_definition_document(
        path, overrides=overrides, direct_overrides=direct_overrides
    )
    return compile_mapping(data)


def resolve_definition_paths(data: dict[str, Any], *, base_dir: str | Path) -> None:
    """Normalize Definition-owned relative paths for every presentation surface."""

    _resolve_paths(data, Path(base_dir).resolve())


def load_dataset_stats_config(
    path: str | Path,
    *,
    overrides: Iterable[str] = (),
    direct_overrides: Mapping[str, Any] | Iterable[tuple[str, Any]] = (),
) -> DatasetStatsConfig:
    config_path = Path(path).resolve()
    loaded = _load_yaml_mapping(config_path)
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
        value = yaml.safe_load(raw_value)
    except yaml.YAMLError as error:
        raise ValueError(f"invalid YAML value: {raw_value!r}") from error
    _validate_yaml_data(value)
    return value


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    if path.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError("configuration file must use a .yaml or .yml extension")
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(str(error)) from error
    except yaml.YAMLError as error:
        raise ValueError(f"invalid YAML configuration: {error}") from error
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError("configuration root must be a YAML mapping")
    _validate_yaml_data(loaded)
    return loaded


def _validate_yaml_data(value: Any, *, path: str = "$", active: set[int] | None = None) -> None:
    if value is None or isinstance(value, (str, int, float, bool)):
        return
    active = set() if active is None else active
    if isinstance(value, dict):
        marker = id(value)
        if marker in active:
            raise ValueError("YAML configuration must not contain recursive aliases")
        active.add(marker)
        try:
            for key, child in value.items():
                if not isinstance(key, str):
                    raise ValueError(f"YAML mapping key at {path} must be a string")
                _validate_yaml_data(child, path=f"{path}.{key}", active=active)
        finally:
            active.remove(marker)
        return
    if isinstance(value, list):
        marker = id(value)
        if marker in active:
            raise ValueError("YAML configuration must not contain recursive aliases")
        active.add(marker)
        try:
            for index, child in enumerate(value):
                _validate_yaml_data(child, path=f"{path}[{index}]", active=active)
        finally:
            active.remove(marker)
        return
    raise ValueError(
        f"YAML value at {path} must be a mapping, list, string, number, boolean, or null"
    )


def _reject_secret_config(data: dict[str, Any]) -> None:
    if "plugins" in data:
        for plugin_instance in data["plugins"] or ():
            if isinstance(plugin_instance, dict):
                config = plugin_instance.get("config")
                if not isinstance(config, dict):
                    continue
                if "api_key" in config:
                    raise ValueError(
                        f"secret configuration field plugins.{plugin_instance.get('name', '<unnamed>')}.config.api_key "
                        "is not allowed; use PERF_TARGET_API_KEY"
                    )
                if plugin_instance.get("plugin", "").rsplit("/", 1)[-1] == "mysql-result-sink":
                    secret_fields = {"host", "port", "user", "password", "database"}
                    if secret_fields.intersection(config):
                        raise ValueError(
                            "MySQL connection fields are runtime-only; use PERF_MYSQL_* environment variables"
                        )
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


def _apply_path(
    data: dict[str, Any],
    path: str,
    value: Any,
    *,
    allow_plugin_identity: bool = False,
) -> None:
    target: dict[str, Any] | list[Any] = data
    keys = [item for item in path.split(".") if item]
    if not keys:
        raise ValueError(f"override path is empty: {path!r}")
    if _blocks_plugin_identity_override(keys) and not allow_plugin_identity:
        raise ValueError(
            "CLI overrides cannot create, select, or replace a Plugin; "
            "edit only existing Plugin instance config fields"
        )
    for key in keys[:-1]:
        if isinstance(target, list):
            if not key.isdecimal() or int(key) >= len(target):
                raise ValueError(f"override path has no Plugin instance index {key!r}")
            child = target[int(key)]
        else:
            child = target.setdefault(key, {})
        if not isinstance(child, (dict, list)):
            raise ValueError(f"override path crosses a scalar at {key!r}")
        target = child
    last = keys[-1]
    if isinstance(target, list):
        if not last.isdecimal() or int(last) >= len(target):
            raise ValueError(f"override path has no Plugin instance index {last!r}")
        target[int(last)] = value
    else:
        target[last] = value


def _blocks_plugin_identity_override(keys: list[str]) -> bool:
    """Reject overrides that select or replace Plugin identity on Activations."""
    return len(keys) >= 2 and keys[0] == "plugins" and keys[-1] == "plugin"


def _resolve_paths(data: dict[str, Any], base: Path) -> None:
    if "plugins" in data:
        fact_store = data.get("benchmark", {}).get("fact_store")
        if isinstance(fact_store, dict) and fact_store.get("database") is not None:
            path = Path(fact_store["database"])
            fact_store["database"] = path if path.is_absolute() else base / path
        for plugin_instance in data.get("plugins", ()):
            if not isinstance(plugin_instance, dict) or not isinstance(plugin_instance.get("config"), dict):
                continue
            config = plugin_instance["config"]
            if config.get("path") is not None:
                located = locate_resource(
                    config["path"],
                    base_dir=base,
                    resource_kind="dataset",
                    require_local_exists=False,
                )
                config["path"] = located.path if located.kind == "local" else located.resource_id
            for key in ("work_dir", "database", "output"):
                if config.get(key) is not None:
                    path = Path(config[key])
                    config[key] = path if path.is_absolute() else base / path
            tokenizer = config.get("tokenizer")
            if isinstance(tokenizer, dict) and tokenizer.get("path") is not None:
                path = Path(tokenizer["path"])
                tokenizer["path"] = path if path.is_absolute() else base / path
        return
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
