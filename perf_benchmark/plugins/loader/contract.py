"""Abstract Loader Plugin contract. Chassis supplies physical load dispatch."""

from __future__ import annotations

from abc import ABC, abstractmethod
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


class LoaderPlugin(ABC):
    """Host-discovered physical-format or Hub-provider adapter (not a Benchmark Activation)."""

    version = "1"
    suffixes: frozenset[str] = frozenset()
    schemes: frozenset[str] = frozenset()
    unprefixed_hub = False

    @property
    @abstractmethod
    def name(self) -> str:
        """Canonical Loader Plugin identity used for dispatch and provenance."""

    @property
    def format(self) -> str | None:
        return self.name if self.suffixes else None

    @property
    def provider(self) -> str | None:
        return None if self.suffixes else self.name

    def handler(self, context: LoaderContext) -> LoaderHandler:
        return BoundPhysicalLoader(
            context,
            name=self.name,
            version=self.version,
            format=self.format,
            provider=self.provider,
        )

    def definition(self) -> LoaderDefinition:
        bound = self.handler

        def factory(context: LoaderContext, _bound=bound) -> LoaderHandler:
            return _bound(context)

        factory.__module__ = type(self).__module__
        factory.__name__ = "handler"
        factory.__qualname__ = f"{type(self).__qualname__}.handler"
        return LoaderDefinition(
            name=self.name,
            version=self.version,
            suffixes=self.suffixes,
            schemes=self.schemes,
            unprefixed_hub=self.unprefixed_hub,
            factory=factory,
        )


def local_definition(name: str, suffix: str) -> LoaderDefinition:
    def factory(context: LoaderContext) -> LoaderHandler:
        return BoundPhysicalLoader(context, name=name, format=name, provider=None)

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
        return BoundPhysicalLoader(context, name=name, format=None, provider=name)

    return LoaderDefinition(
        name=name,
        version="1",
        suffixes=frozenset(),
        schemes=schemes,
        unprefixed_hub=unprefixed_hub,
        factory=factory,
    )


__all__ = ["BoundPhysicalLoader", "LoaderPlugin", "hub_definition", "local_definition"]
