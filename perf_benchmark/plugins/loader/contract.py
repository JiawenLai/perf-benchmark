"""Abstract Loader Plugin contract. Chassis supplies physical load dispatch."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from perf_benchmark.datasets.preparation.loaders.contract import (
    LoaderContext,
    LoaderHandler,
)
from perf_benchmark.datasets.preparation.loaders.support import DatasetLoader
from perf_benchmark.corpus.normalization import InputBatch
from perf_benchmark.plugins.host.registry import PluginRegistry, PluginSpec


class LoaderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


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
    ) -> Iterator[InputBatch]:
        del format_hint
        return self._engine.load(path)

    def load_remote(self, locator: str) -> Iterator[InputBatch]:
        return self._engine.load(locator)

    @property
    def last_plan(self):
        return self._engine.last_plan

    @property
    def last_acquired(self):
        return self._engine.last_acquired


class LoaderPlugin(ABC):
    """Physical-format or Hub-provider plugin registered through the common host."""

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

    def spec(self) -> PluginSpec:
        return PluginSpec(
            name=self.name,
            kind="loader",
            version=self.version,
            config_model=LoaderConfig,
            capabilities={
                "suffixes": tuple(sorted(self.suffixes)),
                "schemes": tuple(sorted(self.schemes)),
                "unprefixed_hub": self.unprefixed_hub,
            },
            factory=self.create,
            source=type(self).__module__,
        )

    def create(self, _config: LoaderConfig, context: object) -> LoaderHandler:
        if not isinstance(context, LoaderContext):
            raise TypeError("loader plugins require LoaderContext")
        return self.handler(context)

    def register(self, registry: PluginRegistry) -> None:
        registry.register(self.spec())


__all__ = ["BoundPhysicalLoader", "LoaderConfig", "LoaderPlugin"]
