"""Independent deterministic discovery for physical Loader definitions."""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import Iterable

from perf_benchmark.datasets.preparation.loaders.contract import LoaderDefinition

logger = logging.getLogger(__name__)


def discover_definitions() -> Iterable[LoaderDefinition]:
    """Yield Loader definitions from ``plugins/loader/<identity>/plugin.py``."""

    package = importlib.import_module("perf_benchmark.plugins.loader")
    for item in sorted(pkgutil.iter_modules(package.__path__), key=lambda item: item.name):
        if not item.ispkg or item.name in {"__pycache__"}:
            continue
        module_name = f"perf_benchmark.plugins.loader.{item.name}.plugin"
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as error:
            if error.name == module_name:
                continue
            raise
        definition = getattr(module, "DEFINITION", None)
        if not isinstance(definition, LoaderDefinition):
            plugin = getattr(module, "PLUGIN", None)
            if plugin is None or not hasattr(plugin, "definition"):
                raise TypeError(f"Loader module {module_name!r} must define DEFINITION")
            definition = plugin.definition()
        logger.debug(
            "loader_definition_discovered module=%s name=%s suffixes=%s schemes=%s",
            module_name,
            definition.name,
            sorted(definition.suffixes),
            sorted(definition.schemes),
        )
        yield definition


__all__ = ["discover_definitions"]
