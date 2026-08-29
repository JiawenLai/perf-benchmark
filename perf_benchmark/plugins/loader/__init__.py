"""Physical Loader family marker and independent entry-point registration."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def register_loaders(catalog: object) -> None:
    """Register physical Loader definitions without Benchmark Plugin activation."""

    from perf_benchmark.plugins.loader.discovery import discover_definitions

    registered = 0
    for definition in discover_definitions():
        catalog.register(definition)
        registered += 1
    logger.info("loader_discovery_complete registered=%d", registered)


__all__ = ["register_loaders"]
