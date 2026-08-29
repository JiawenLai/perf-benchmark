from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from perf_benchmark.plugins.host.catalog import frozen_catalog

CONTRACT_SLOTS = ("dataset", "workload", "protocol", "selection")
DEFAULT_ACTIVATION_NAMES = {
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
        if parts[:1] == ["activation"] and len(parts) == 3 and parts[2] == "plugin":
            _reject_index_name(parts[1])
            _ensure_activation(data, name=parts[1], plugin=_plugin_identity(value))
            continue
        queued.append((path, value))
    if default_selection:
        _default_selection(data)
    canonical: list[tuple[str, Any]] = []
    for path, value in queued:
        parts = [item for item in path.split(".") if item]
        if parts[:1] == ["activation"]:
            canonical.append(_resolve_activation_field(data, parts, value))
        elif parts and parts[0] in CONTRACT_SLOTS:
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
            "Direct CLI cannot address Activations by list index; "
            "use --activation.<name>.* or --set activations.N"
        )


def _activations(data: dict[str, Any]) -> list[Any]:
    activations = data.setdefault("activations", [])
    if not isinstance(activations, list):
        raise ValueError("activations must be a list")
    return activations


def _contract_index(data: dict[str, Any], contract: str) -> int | None:
    activations = data.get("activations")
    if not isinstance(activations, list):
        return None
    catalog = frozen_catalog()
    matches: list[int] = []
    for index, item in enumerate(activations):
        if not isinstance(item, dict):
            continue
        plugin = item.get("plugin")
        if not isinstance(plugin, str) or not plugin:
            continue
        if contract in catalog.resolve(plugin).provides:
            matches.append(index)
    if len(matches) > 1:
        raise ValueError(
            f"Direct CLI {contract!r} requires a unique Activation, got {len(matches)}"
        )
    return matches[0] if matches else None


def _named_activation_index(data: dict[str, Any], name: str) -> int | None:
    activations = data.get("activations")
    if not isinstance(activations, list):
        return None
    matches = [
        index
        for index, item in enumerate(activations)
        if isinstance(item, dict) and item.get("name") == name
    ]
    if len(matches) > 1:
        raise ValueError(f"activation names must be unique: {name!r}")
    return matches[0] if matches else None


def _ensure_activation(data: dict[str, Any], *, name: str, plugin: str) -> int:
    activations = _activations(data)
    for index, item in enumerate(activations):
        if isinstance(item, dict) and item.get("name") == name:
            item["plugin"] = plugin
            item.setdefault("config", {})
            return index
    activations.append({"name": name, "plugin": plugin, "config": {}})
    return len(activations) - 1


def _set_contract_plugin(data: dict[str, Any], contract: str, plugin: str) -> None:
    descriptor = frozen_catalog().resolve(plugin)
    if contract not in descriptor.provides:
        raise ValueError(f"Plugin {plugin!r} does not provide Host Contract {contract!r}")
    index = _contract_index(data, contract)
    if index is None:
        _ensure_activation(data, name=DEFAULT_ACTIVATION_NAMES[contract], plugin=plugin)
        return
    activation = data["activations"][index]
    if not isinstance(activation, dict):
        raise ValueError(f"Activation at index {index} must be a mapping")
    activation["plugin"] = plugin
    activation.setdefault("config", {})


def _default_selection(data: dict[str, Any]) -> None:
    if _contract_index(data, "selection") is not None:
        return
    if not any(
        _contract_index(data, contract) is not None
        for contract in ("dataset", "workload", "protocol")
    ):
        return
    _ensure_activation(data, name="selection", plugin="selection")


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
            f"Plugin Activation; pass --{contract}-plugin"
        )
    return (f"activations.{index}.config.{'.'.join(remainder)}", value)


def _resolve_activation_field(
    data: dict[str, Any], parts: list[str], value: Any
) -> tuple[str, Any]:
    if len(parts) < 3:
        raise ValueError(f"Direct CLI activation path is incomplete: {'.'.join(parts)}")
    name = parts[1]
    _reject_index_name(name)
    remainder = parts[2:]
    index = _named_activation_index(data, name)
    if index is None:
        raise ValueError(
            f"no Activation named {name!r}; set --activation.{name}.plugin first"
        )
    if remainder[0] == "criticality" and len(remainder) == 1:
        return (f"activations.{index}.criticality", value)
    if remainder[0] == "plugin":
        return (f"activations.{index}.{'.'.join(remainder)}", value)
    if remainder[0] == "config":
        config_path = ".".join(remainder[1:])
        if not config_path:
            return (f"activations.{index}.config", value)
        return (f"activations.{index}.config.{config_path}", value)
    return (f"activations.{index}.config.{'.'.join(remainder)}", value)


def _reject_concurrency_list(path: str, value: Any) -> None:
    if path.rsplit(".", 1)[-1] != "concurrency":
        return
    if isinstance(value, (list, tuple)) or (isinstance(value, str) and "," in value):
        raise ValueError(
            "workload concurrency must be a single integer; "
            "comma-separated lists are not Direct CLI Sweep Points"
        )
