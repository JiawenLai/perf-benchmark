from __future__ import annotations

from importlib import import_module
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import yaml

from perf_benchmark.hooks.registry import HookRegistry


def load_entrypoints(registry: HookRegistry) -> None:
    for entrypoint in entry_points(group="perf_benchmark.hooks"):
        entrypoint.load()(registry)


def load_module(registry: HookRegistry, module_name: str) -> None:
    register = getattr(import_module(module_name), "register", None)
    if not callable(register):
        raise TypeError(f"{module_name} must define register(registry)")
    register(registry)


def load_manifest(registry: HookRegistry, path: Path) -> None:
    with path.open("r", encoding="utf-8") as stream:
        manifest = yaml.safe_load(stream)
    modules = manifest.get("modules") if isinstance(manifest, dict) else None
    if not isinstance(modules, list) or not all(isinstance(item, str) for item in modules):
        raise TypeError(f"{path}: modules must be a list of import paths")
    for module_name in modules:
        load_module(registry, module_name)


def load_configured(registry: HookRegistry, value: Any, base_dir: Path) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise TypeError("hooks must be an object")
    modules = value.get("modules", [])
    manifests = value.get("manifests", [])
    if not isinstance(modules, list) or not all(isinstance(item, str) for item in modules):
        raise TypeError("hooks.modules must be a list of import paths")
    if not isinstance(manifests, list) or not all(isinstance(item, str) for item in manifests):
        raise TypeError("hooks.manifests must be a list of paths")
    for module_name in modules:
        load_module(registry, module_name)
    for manifest in manifests:
        path = Path(manifest).expanduser()
        load_manifest(registry, path if path.is_absolute() else base_dir / path)


__all__ = ["load_configured", "load_entrypoints", "load_manifest", "load_module"]
