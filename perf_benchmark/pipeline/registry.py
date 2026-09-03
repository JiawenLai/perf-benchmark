from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Callable, TypeVar

from perf_benchmark.core.errors import PluginNotFound

logger = logging.getLogger("perf_benchmark.pipeline.registry")
FactoryT = TypeVar("FactoryT", bound=Callable[[], object])


@dataclass(frozen=True, slots=True)
class PluginSpec:
    name: str
    stage: str
    entrypoint: Callable[[], object]
    description: str
    settings_schema: Callable[[dict], dict] | None = None


class StageRegistry:
    STAGES = (
        "loader", "normalization", "selector", "executor",
        "scheduler", "metrics", "saver", "exporter",
    )

    def __init__(self) -> None:
        self._specs: dict[tuple[str, str], PluginSpec] = {}

    def register(
        self,
        *,
        stage: str,
        name: str,
        description: str,
        settings_schema: Callable[[dict], dict] | None = None,
        replace: bool = False,
    ) -> Callable[[FactoryT], FactoryT]:
        """Register a class or factory without constructing or wrapping it."""
        def decorate(factory: FactoryT) -> FactoryT:
            if stage not in self.STAGES:
                raise ValueError(f"unknown stage: {stage}")
            key = (stage, name)
            if key in self._specs and not replace:
                raise ValueError(f"plugin already registered: {stage}:{name}")
            self._specs[key] = PluginSpec(name, stage, factory, description, settings_schema)
            logger.debug(
                "registered stage plugin stage=%s plugin=%s replace=%s", stage, name, replace,
            )
            return factory

        return decorate

    def copy(self) -> StageRegistry:
        """Copy the directory while sharing immutable plugin definitions."""
        registry = StageRegistry()
        registry._specs = self._specs.copy()
        return registry

    def resolve(self, stage: str, name: str) -> PluginSpec:
        try:
            return self._specs[(stage, name)]
        except KeyError as exc:
            raise PluginNotFound(f"plugin not found: {stage}:{name}") from exc

    def create(self, stage: str, name: str, settings: dict) -> object:
        spec = self.resolve(stage, name)
        if spec.settings_schema is not None:
            spec.settings_schema(settings)
        plugin = spec.entrypoint()
        logger.debug("created stage plugin stage=%s plugin=%s implementation=%s", stage, name, type(plugin).__name__)
        return plugin

    def names(self, stage: str) -> tuple[str, ...]:
        return tuple(sorted(name for item_stage, name in self._specs if item_stage == stage))


__all__ = ["PluginSpec", "StageRegistry"]
