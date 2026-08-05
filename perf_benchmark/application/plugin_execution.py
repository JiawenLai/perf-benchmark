"""Registry-free execution helpers for frozen Plugin bindings."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, TypeAdapter

from perf_benchmark.core.plugins import PluginBinding


def reconstruct_plugin_config(
    binding: PluginBinding,
    config_type: Any,
    *,
    legacy: BaseModel | None = None,
) -> BaseModel:
    """Rebuild strict Plugin config from the immutable binding.

    ``legacy`` is accepted only as a migration check. It never supplies runtime
    values, which makes a frozen graph authoritative after composition.
    """

    if binding.factory is None:
        raise ValueError(
            f"frozen Plugin binding {binding.category}/{binding.name} has no factory"
        )
    payload = {"kind": binding.name, **binding.config}
    try:
        model = TypeAdapter(config_type).validate_python(payload)
    except Exception as error:
        raise ValueError(
            f"frozen Plugin binding {binding.category}/{binding.name} has invalid config"
        ) from error
    if legacy is not None and _canonical_config(legacy) != _canonical_config(model):
        raise ValueError(
            f"frozen Plugin binding {binding.category}/{binding.name} does not match "
            "the caller Plugin config"
        )
    return model


def _canonical_config(model: BaseModel) -> dict[str, object]:
    return model.model_dump(mode="json", exclude={"kind"})
