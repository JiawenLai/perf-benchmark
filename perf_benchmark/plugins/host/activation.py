"""Frozen Plugin Activation and Host Contract Binding values.

This module is deliberately separate from the startup Catalog.  The Catalog
owns discovery and validation; these values are the immutable hand-off used by
configuration and runtime composition.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from perf_benchmark.core.freeze import copy_value


@dataclass(frozen=True, slots=True)
class PluginActivation:
    """A validated, immutable activation of one Plugin descriptor."""

    name: str
    plugin: str
    version: str
    scope: str
    config: Mapping[str, object]
    criticality: str = "required"
    provides: tuple[str, ...] = ()
    manifest: Mapping[str, object] = field(default_factory=dict)
    factory: object | None = field(default=None, repr=False, compare=False)
    order: int = 0

    def __post_init__(self) -> None:
        if not self.name or not self.plugin or not self.version:
            raise ValueError("Plugin Activation identity must not be empty")
        if self.scope not in {"host", "run", "execution"}:
            raise ValueError(f"unsupported Activation scope: {self.scope!r}")
        if not self.criticality:
            raise ValueError("Plugin Activation criticality must not be empty")
        object.__setattr__(self, "config", copy_value(self.config, frozen=True))
        object.__setattr__(self, "provides", tuple(self.provides))
        object.__setattr__(self, "manifest", copy_value(self.manifest, frozen=True))

    @property
    def category(self) -> str:
        if not self.provides:
            raise ValueError(f"Plugin Activation {self.name!r} provides no Host Contract")
        return self.provides[0]

    @property
    def capabilities(self) -> Mapping[str, object]:
        return self.manifest.get("capabilities", {})

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "plugin": self.plugin,
            "version": self.version,
            "scope": self.scope,
            "config": copy_value(self.config, frozen=False),
            "criticality": self.criticality,
            "provides": list(self.provides),
            "manifest": copy_value(self.manifest, frozen=False),
        }


@dataclass(frozen=True, slots=True)
class ContractBinding:
    """A deterministic binding between a Host Contract slot and an Activation."""

    contract: str
    version: str
    activation_name: str
    order: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "contract": self.contract,
            "version": self.version,
            "activation": self.activation_name,
            "order": self.order,
        }


__all__ = ["ContractBinding", "PluginActivation"]
