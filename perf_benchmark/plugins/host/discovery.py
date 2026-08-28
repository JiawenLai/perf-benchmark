"""Deterministic discovery of in-tree Benchmark Plugin implementations."""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import Iterator
from types import ModuleType

logger = logging.getLogger(__name__)


def iter_plugin_modules(*, family: str | None = None) -> Iterator[ModuleType]:
    """Yield canonical ``plugin.py`` modules in stable package order."""

    root = importlib.import_module("perf_benchmark.plugins")
    families = (
        (family,)
        if family is not None
        else tuple(
            item.name
            for item in sorted(pkgutil.iter_modules(root.__path__), key=lambda item: item.name)
            if item.ispkg and item.name not in {"host", "loader"}
        )
    )
    for family_name in families:
        family_module = importlib.import_module(f"perf_benchmark.plugins.{family_name}")
        identities = sorted(
            item.name
            for item in pkgutil.iter_modules(family_module.__path__)
            if item.ispkg
        )
        for identity in identities:
            module_name = f"perf_benchmark.plugins.{family_name}.{identity}.plugin"
            try:
                module = importlib.import_module(module_name)
            except ModuleNotFoundError as error:
                if error.name == module_name:
                    continue
                raise
            logger.debug(
                "plugin_module_discovered module=%s family=%s identity=%s",
                module_name,
                family_name,
                identity,
            )
            yield module


def iter_plugins(*, family: str | None = None) -> Iterator[object]:
    """Yield one ``PLUGIN`` object from every discovered Benchmark Plugin module."""

    for module in iter_plugin_modules(family=family):
        plugin = getattr(module, "PLUGIN", None)
        if plugin is None:
            raise TypeError(f"Plugin module {module.__name__!r} must define PLUGIN")
        logger.debug(
            "plugin_instance_discovered module=%s plugin=%s",
            module.__name__,
            getattr(plugin, "plugin", getattr(plugin, "name", type(plugin).__name__)),
        )
        yield plugin


__all__ = ["iter_plugin_modules", "iter_plugins"]
