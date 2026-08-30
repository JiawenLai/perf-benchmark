from __future__ import annotations

from importlib import import_module
from importlib.metadata import entry_points
import logging
from pathlib import Path
from typing import Any

import yaml

from perf_benchmark.pipeline.registry import StageRegistry

logger = logging.getLogger("perf_benchmark.discovery")


def load_entrypoints(registry: StageRegistry) -> None:
    for entrypoint in entry_points(group="perf_benchmark.plugins"):
        logger.debug("loading plugin entrypoint name=%s value=%s", entrypoint.name, entrypoint.value)
        register = entrypoint.load()
        register(registry)
        logger.info("loaded plugin entrypoint name=%s", entrypoint.name)


def load_module(registry: StageRegistry, module_name: str) -> None:
    logger.debug("loading plugin module module=%s", module_name)
    module = import_module(module_name)
    register = getattr(module, "register", None)
    if not callable(register):
        raise TypeError(f"{module_name} must define register(registry)")
    register(registry)
    logger.info("loaded plugin module module=%s", module_name)


def load_manifest(registry: StageRegistry, path: Path) -> None:
    logger.debug("loading plugin manifest path=%s", path)
    with path.open("r", encoding="utf-8") as stream:
        manifest = yaml.safe_load(stream)
    modules = manifest.get("modules") if isinstance(manifest, dict) else None
    if not isinstance(modules, list) or not all(isinstance(item, str) for item in modules):
        raise TypeError(f"{path}: modules must be a list of import paths")
    for module_name in modules:
        load_module(registry, module_name)
    logger.info("loaded plugin manifest path=%s modules=%d", path, len(modules))


def load_configured(registry: StageRegistry, value: Any, base_dir: Path) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise TypeError("plugins must be an object")
    modules = value.get("modules", [])
    manifests = value.get("manifests", [])
    if not isinstance(modules, list) or not all(isinstance(item, str) for item in modules):
        raise TypeError("plugins.modules must be a list of import paths")
    if not isinstance(manifests, list) or not all(isinstance(item, str) for item in manifests):
        raise TypeError("plugins.manifests must be a list of paths")
    for module_name in modules:
        load_module(registry, module_name)
    for manifest in manifests:
        path = Path(manifest).expanduser()
        load_manifest(registry, path if path.is_absolute() else base_dir / path)
    logger.debug(
        "configured plugin discovery complete modules=%d manifests=%d base_dir=%s",
        len(modules),
        len(manifests),
        base_dir,
    )
