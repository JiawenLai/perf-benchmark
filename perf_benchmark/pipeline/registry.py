from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, fields, is_dataclass, replace
import logging
from types import MappingProxyType
from typing import Any, TypeVar

from perf_benchmark.core.errors import PluginNotFound

logger = logging.getLogger("perf_benchmark.pipeline.registry")
FactoryT = TypeVar("FactoryT", bound=Callable[[object], object])
SettingsParser = Callable[[dict[str, Any]], object]


@dataclass(frozen=True, slots=True)
class PluginSpec:
    name: str
    stage: str
    factory: Callable[[object], object]
    description: str
    settings_parser: SettingsParser


@dataclass(frozen=True, slots=True)
class StageBinding:
    spec: PluginSpec
    settings: object
    plugin: object

    @property
    def name(self) -> str:
        return self.spec.name


def _freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    if is_dataclass(value) and not isinstance(value, type):
        params = getattr(type(value), "__dataclass_params__", None)
        if params is None or not params.frozen:
            raise TypeError("parsed dataclass settings must be frozen")
        updates = {}
        for item in fields(value):
            current = getattr(value, item.name)
            frozen = _freeze(current)
            if item.init:
                updates[item.name] = frozen
            elif frozen is not current:
                raise TypeError(
                    f"parsed dataclass setting {item.name!r} must already be immutable"
                )
        return replace(value, **updates)
    return value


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
        settings_parser: SettingsParser,
        replace: bool = False,
    ) -> Callable[[FactoryT], FactoryT]:
        """Register a class or factory without constructing or wrapping it."""
        def decorate(factory: FactoryT) -> FactoryT:
            if stage not in self.STAGES:
                raise ValueError(f"unknown stage: {stage}")
            key = (stage, name)
            if key in self._specs and not replace:
                raise ValueError(f"plugin already registered: {stage}:{name}")
            self._specs[key] = PluginSpec(name, stage, factory, description, settings_parser)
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

    def bind(self, stage: str, name: str, settings: dict[str, Any]) -> StageBinding:
        spec = self.resolve(stage, name)
        parsed = _freeze(spec.settings_parser(deepcopy(settings)))
        plugin = spec.factory(parsed)
        logger.debug(
            "bound stage plugin stage=%s plugin=%s implementation=%s",
            stage, name, type(plugin).__name__,
        )
        return StageBinding(spec, parsed, plugin)

    def bind_pipeline(
        self,
        pipeline: Mapping[str, object],
    ) -> Mapping[str, StageBinding]:
        unknown = set(pipeline) - set(self.STAGES)
        if unknown:
            raise ValueError(f"unknown pipeline stages: {', '.join(sorted(unknown))}")
        parsed: list[tuple[PluginSpec, object]] = []
        for stage in self.STAGES:
            selected = pipeline.get(stage)
            if selected is None:
                raise ValueError(f"pipeline.{stage}.plugin is required")
            if not isinstance(selected, Mapping):
                raise ValueError(f"pipeline.{stage} must be an object")
            name = selected.get("plugin")
            if not isinstance(name, str) or not name:
                raise ValueError(f"pipeline.{stage}.plugin is required")
            raw_settings = selected.get("settings", {})
            if not isinstance(raw_settings, dict):
                raise ValueError(f"pipeline.{stage}.settings must be an object")
            spec = self.resolve(stage, name)
            parsed.append((spec, _freeze(spec.settings_parser(deepcopy(raw_settings)))))
        return MappingProxyType({
            spec.stage: StageBinding(spec, settings, spec.factory(settings))
            for spec, settings in parsed
        })

    def names(self, stage: str) -> tuple[str, ...]:
        return tuple(sorted(name for item_stage, name in self._specs if item_stage == stage))


__all__ = ["PluginSpec", "StageBinding", "StageRegistry"]
