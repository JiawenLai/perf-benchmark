"""Independent Plugins shipped with the Chassis distribution."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from perf_benchmark.plugins.host.catalog import IndependentPluginCatalog

logger = logging.getLogger(__name__)


def register(catalog: IndependentPluginCatalog) -> None:
    """Register every discovered in-tree Plugin in deterministic order."""

    from perf_benchmark.plugins.host.discovery import iter_plugins

    registered = 0
    for plugin in iter_plugins():
        register_plugin = getattr(plugin, "register", None)
        if not callable(register_plugin):
            raise TypeError(f"Plugin {type(plugin).__name__!r} must expose register(catalog)")
        logger.debug(
            "plugin_registration_begin plugin=%s implementation=%s",
            getattr(plugin, "plugin", getattr(plugin, "name", type(plugin).__name__)),
            type(plugin).__module__,
        )
        register_plugin(catalog)
        registered += 1
        logger.debug(
            "plugin_registration_complete plugin=%s registered=%d",
            getattr(plugin, "plugin", getattr(plugin, "name", type(plugin).__name__)),
            registered,
        )
    logger.info("plugin_discovery_complete registered=%d", registered)


__all__ = ["register"]
