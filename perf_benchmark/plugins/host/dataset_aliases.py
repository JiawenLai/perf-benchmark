"""Catalog-backed Dataset Plugin identity lookup for Chassis adapters."""

from __future__ import annotations

from pathlib import Path

from perf_benchmark.plugins.host.catalog import frozen_catalog


def dataset_plugin_for_alias(alias: str) -> str | None:
    """Resolve a Plugin id or bound Profile name to an installed Dataset Plugin."""

    text = alias.strip().casefold()
    if not text:
        return None
    catalog = frozen_catalog()
    for item in catalog.installed():
        if "dataset" not in tuple(item.get("provides") or ()):
            continue
        plugin = str(item["plugin"])
        names = {plugin.casefold()}
        profile = item.get("capabilities", {}).get("dataset", {}).get("profile")
        if profile:
            names.add(str(profile).casefold())
        if text in names:
            return plugin
    return None


def dataset_profile_used_as_locator(locator: str | Path) -> str | None:
    """Return a Dataset Plugin id when a locator is actually a Plugin/Profile name."""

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
    return dataset_plugin_for_alias(parts[0]) if len(parts) == 1 else None


__all__ = ["dataset_plugin_for_alias", "dataset_profile_used_as_locator"]
