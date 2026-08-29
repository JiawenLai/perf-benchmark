"""Registry-free execution helpers for frozen Plugin bindings."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, TypeAdapter

from perf_benchmark.plugins.host.activation import PluginBinding


def reconstruct_plugin_config(
    binding: PluginBinding,
    config_type: Any,
) -> BaseModel:
    """Rebuild strict Plugin config from the immutable binding."""

    payload = {"kind": binding.name, **binding.config}
    try:
        model = TypeAdapter(config_type).validate_python(payload)
    except Exception as error:
        raise ValueError(
            f"frozen Plugin binding {binding.category}/{binding.name} has invalid config"
        ) from error
    return model
