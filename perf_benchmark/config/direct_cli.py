from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from perf_benchmark.plugins.host.registry import plugin_registry

REQUIRED_PLUGIN_KINDS = ("dataset", "workload", "protocol", "selection")
DEFAULT_PLUGIN_NAMES = {
    "dataset": "dataset",
    "selection": "selection",
    "workload": "workload",
    "protocol": "protocol",
}
PLUGIN_IDENTITY_FLAGS = {
    "dataset-plugin": "dataset",
    "workload-plugin": "workload",
    "protocol-plugin": "protocol",
}


def apply_direct_overrides(
    data: dict[str, Any],
    overlays: Iterable[tuple[str, Any]],
    *,
    apply_path: Callable[[str, Any], None],
    default_selection: bool = False,
) -> None:
    items = list(overlays)
    if not items:
        return
    queued: list[tuple[str, Any]] = []
    for path, value in items:
        contract = PLUGIN_IDENTITY_FLAGS.get(path)
        if contract is not None:
            _set_contract_plugin(data, contract, _plugin_identity(value))
            continue
        parts = [item for item in path.split(".") if item]
        if parts[:1] == ["plugin"] and len(parts) == 3 and parts[2] == "plugin":
            _reject_index_name(parts[1])
            _ensure_plugin(data, name=parts[1], plugin=_plugin_identity(value))
            continue
        queued.append((path, value))
    if default_selection:
        _default_selection(data)
    canonical: list[tuple[str, Any]] = []
    for path, value in queued:
        parts = [item for item in path.split(".") if item]
        if parts[:1] == ["plugin"]:
            canonical.append(_resolve_plugin_field(data, parts, value))
        elif parts and parts[0] in REQUIRED_PLUGIN_KINDS:
            canonical.append(_resolve_contract_config(data, parts, value))
        else:
            canonical.append((path, value))
    for path, value in sorted(canonical, key=lambda item: item[0].count(".")):
        _reject_concurrency_list(path, value)
        apply_path(path, value)


def _plugin_identity(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Plugin identity must be a non-empty string")
    return value


def _reject_index_name(name: str) -> None:
    if name.isdecimal():
        raise ValueError(
            "Direct CLI cannot address plugins by list index; "
            "use --plugin.<name>.* or --set plugins.N"
        )


def _plugins(data: dict[str, Any]) -> list[Any]:
    plugins = data.setdefault("plugins", [])
    if not isinstance(plugins, list):
        raise ValueError("plugins must be a list")
    return plugins


def _contract_index(data: dict[str, Any], contract: str) -> int | None:
    plugins = data.get("plugins")
    if not isinstance(plugins, list):
        return None
    registry = plugin_registry()
    matches: list[int] = []
    for index, item in enumerate(plugins):
        if not isinstance(item, dict):
            continue
        plugin = item.get("plugin")
        if not isinstance(plugin, str) or not plugin:
            continue
        if registry.resolve_plugin(plugin).kind == contract:
            matches.append(index)
    if len(matches) > 1:
        raise ValueError(
            f"Direct CLI {contract!r} requires a unique Plugin instance, got {len(matches)}"
        )
    return matches[0] if matches else None


def _named_plugin_index(data: dict[str, Any], name: str) -> int | None:
    plugins = data.get("plugins")
    if not isinstance(plugins, list):
        return None
    matches = [
        index
        for index, item in enumerate(plugins)
        if isinstance(item, dict) and item.get("name") == name
    ]
    if len(matches) > 1:
        raise ValueError(f"plugin names must be unique: {name!r}")
    return matches[0] if matches else None


def _ensure_plugin(data: dict[str, Any], *, name: str, plugin: str) -> int:
    plugins = _plugins(data)
    for index, item in enumerate(plugins):
        if isinstance(item, dict) and item.get("name") == name:
            item["plugin"] = plugin
            item.setdefault("config", {})
            return index
    plugins.append({"name": name, "plugin": plugin, "config": {}})
    return len(plugins) - 1


def _set_contract_plugin(data: dict[str, Any], contract: str, plugin: str) -> None:
    spec = plugin_registry().resolve_plugin(plugin)
    if contract != spec.kind:
        raise ValueError(f"Plugin {plugin!r} does not provide Host Contract {contract!r}")
    index = _contract_index(data, contract)
    if index is None:
        _ensure_plugin(data, name=DEFAULT_PLUGIN_NAMES[contract], plugin=plugin)
        return
    declaration = data["plugins"][index]
    if not isinstance(declaration, dict):
        raise ValueError(f"Plugin instance at index {index} must be a mapping")
    declaration["plugin"] = plugin
    declaration.setdefault("config", {})


def _default_selection(data: dict[str, Any]) -> None:
    if _contract_index(data, "selection") is not None:
        return
    if not any(
        _contract_index(data, contract) is not None
        for contract in ("dataset", "workload", "protocol")
    ):
        return
    _ensure_plugin(data, name="selection", plugin="selection")


def _resolve_contract_config(
    data: dict[str, Any], parts: list[str], value: Any
) -> tuple[str, Any]:
    contract, remainder = parts[0], parts[1:]
    if not remainder:
        raise ValueError(f"Direct CLI {contract!r} path requires a field")
    index = _contract_index(data, contract)
    if index is None:
        raise ValueError(
            f"Direct CLI {contract}.{'.'.join(remainder)} requires a {contract} "
            f"Plugin instance; pass --{contract}-plugin"
        )
    return (f"plugins.{index}.config.{'.'.join(remainder)}", value)


def _resolve_plugin_field(
    data: dict[str, Any], parts: list[str], value: Any
) -> tuple[str, Any]:
    if len(parts) < 3:
        raise ValueError(f"Direct CLI plugin path is incomplete: {'.'.join(parts)}")
    name = parts[1]
    _reject_index_name(name)
    remainder = parts[2:]
    index = _named_plugin_index(data, name)
    if index is None:
        raise ValueError(
            f"no Plugin instance named {name!r}; set --plugin.{name}.plugin first"
        )
    if remainder[0] == "criticality" and len(remainder) == 1:
        return (f"plugins.{index}.criticality", value)
    if remainder[0] == "plugin":
        return (f"plugins.{index}.{'.'.join(remainder)}", value)
    if remainder[0] == "config":
        config_path = ".".join(remainder[1:])
        if not config_path:
            return (f"plugins.{index}.config", value)
        return (f"plugins.{index}.config.{config_path}", value)
    return (f"plugins.{index}.config.{'.'.join(remainder)}", value)


def _reject_concurrency_list(path: str, value: Any) -> None:
    if path.rsplit(".", 1)[-1] != "concurrency":
        return
    if isinstance(value, (list, tuple)) or (isinstance(value, str) and "," in value):
        raise ValueError(
            "workload concurrency must be a single integer; "
            "comma-separated lists are not Direct CLI Sweep Points"
        )
