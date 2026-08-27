"""Loader Plugin packaging helpers."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderDefinition,
    LoaderHandler,
)
from perf_benchmark.datasets.preparation.loaders.support import DatasetLoader
from perf_benchmark.datasets.preparation.profile_contract import ProfileInputBatch


class BoundPhysicalLoader:
    """Adapter that exposes one physical Loader Plugin identity."""

    def __init__(
        self,
        context: LoaderContext,
        *,
        name: str,
        version: str = "1",
        format: str | None = None,
        provider: str | None = None,
    ) -> None:
        self.name = name
        self.version = version
        self._engine = DatasetLoader(
            memory_bytes=context.memory_bytes,
            format=format,
            split=context.split,
            plugin_name=name,
            plugin_version=version,
            provider=provider,
        )

    def load_local(
        self, path: Path, *, format_hint: str | None = None
    ) -> Iterator[ProfileInputBatch]:
        del format_hint
        return self._engine.load(path)

    def load_remote(self, locator: str) -> Iterator[ProfileInputBatch]:
        return self._engine.load(locator)

    @property
    def last_plan(self):
        return self._engine.last_plan

    @property
    def last_acquired(self):
        return self._engine.last_acquired


def local_definition(name: str, suffix: str) -> LoaderDefinition:
    def factory(context: LoaderContext) -> LoaderHandler:
        return BoundPhysicalLoader(
            context, name=name, format=name, provider=None
        )

    return LoaderDefinition(
        name=name,
        version="1",
        suffixes=frozenset({suffix}),
        schemes=frozenset(),
        unprefixed_hub=False,
        factory=factory,
    )


def hub_definition(
    name: str, *, schemes: frozenset[str], unprefixed_hub: bool = False
) -> LoaderDefinition:
    def factory(context: LoaderContext) -> LoaderHandler:
        return BoundPhysicalLoader(
            context, name=name, format=None, provider=name
        )

    return LoaderDefinition(
        name=name,
        version="1",
        suffixes=frozenset(),
        schemes=schemes,
        unprefixed_hub=unprefixed_hub,
        factory=factory,
    )


__all__ = ["BoundPhysicalLoader", "hub_definition", "local_definition"]
