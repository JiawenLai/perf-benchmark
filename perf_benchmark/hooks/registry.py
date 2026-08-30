from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Callable

from perf_benchmark.core.errors import HookNotFound
from perf_benchmark.hooks.contracts import LifecycleHook

logger = logging.getLogger("perf_benchmark.hooks.registry")


@dataclass(frozen=True, slots=True)
class HookSpec:
    name: str
    entrypoint: Callable[[dict], LifecycleHook]
    version: str
    description: str
    settings_schema: Callable[[dict], dict] | None = None


class HookRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, HookSpec] = {}

    def register(self, spec: HookSpec, *, replace: bool = False) -> None:
        if spec.name in self._specs and not replace:
            raise ValueError(f"hook already registered: {spec.name}")
        self._specs[spec.name] = spec
        logger.debug("registered hook=%s version=%s replace=%s", spec.name, spec.version, replace)

    def resolve(self, name: str) -> HookSpec:
        try:
            return self._specs[name]
        except KeyError as exc:
            raise HookNotFound(f"hook not found: {name}") from exc

    def create(self, name: str, settings: dict) -> LifecycleHook:
        spec = self.resolve(name)
        if spec.settings_schema is not None:
            spec.settings_schema(settings)
        hook = spec.entrypoint(dict(settings))
        logger.debug("created hook=%s implementation=%s", name, type(hook).__name__)
        return hook

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._specs))


__all__ = ["HookRegistry", "HookSpec"]
