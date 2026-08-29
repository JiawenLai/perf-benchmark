"""Public Benchmark Definition and its Chassis compiler."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from perf_benchmark.plugins.host.contracts import (
    CANONICAL_CONTRACT_TYPES,
    DefinitionCompileContext,
    ProtocolProvider,
    DatasetProvider,
    SelectionCompilation,
    WorkloadCompilation,
)
from perf_benchmark.plugins.host.registry import PluginInstance, plugin_registry
from perf_benchmark.results.quality_config import QualityConfig


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PluginDefinition(_StrictModel):
    name: str = Field(min_length=1)
    plugin: str = Field(min_length=1)
    config: dict[str, Any] = Field(default_factory=dict)
    criticality: str = "required"

    @model_validator(mode="after")
    def validate_criticality(self) -> "PluginDefinition":
        if self.criticality not in {"required", "optional"}:
            raise ValueError("plugin criticality must be required or optional")
        return self


class FactStoreDefinition(_StrictModel):
    database: Path
    queue_size: int = Field(default=1000, gt=0)
    batch_size: int = Field(default=200, gt=0)
    flush_interval_s: float = Field(default=0.2, gt=0)


class BenchmarkChassisDefinition(_StrictModel):
    seed: int = 2024
    quality: QualityConfig = Field(default_factory=QualityConfig)
    fact_store: FactStoreDefinition


class BenchmarkDefinition(_StrictModel):
    benchmark: BenchmarkChassisDefinition
    plugins: tuple[PluginDefinition, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_names(self) -> "BenchmarkDefinition":
        names = [item.name for item in self.plugins]
        if len(names) != len(set(names)):
            raise ValueError("plugin names must be unique")
        return self


@dataclass(frozen=True, slots=True)
class BenchmarkCompilation:
    """Definition compiler output: Chassis settings plus configured Plugins."""

    chassis: BenchmarkChassisDefinition
    instances: tuple[PluginInstance, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "instances", tuple(self.instances))
        if tuple(item.order for item in self.instances) != tuple(range(len(self.instances))):
            raise ValueError("compiled Plugin instance order must be contiguous from zero")
        names = tuple(item.name for item in self.instances)
        if len(names) != len(set(names)):
            raise ValueError("compiled Plugin instance names must be unique")
        for instance in self.instances:
            expected = CANONICAL_CONTRACT_TYPES.get(instance.kind)
            if expected is None or not isinstance(instance.provider, expected):
                raise TypeError(f"{instance.kind} Plugin did not return its typed Host Contract")
        for kind in ("dataset", "selection", "workload", "protocol"):
            self.plugin(kind)

    def plugins(self, kind: str) -> tuple[PluginInstance, ...]:
        return tuple(item for item in self.instances if item.kind == kind)

    def plugin(self, kind: str) -> PluginInstance:
        matches = self.plugins(kind)
        if len(matches) != 1:
            raise ValueError(
                f"Benchmark Definition requires exactly one {kind!r} plugin, got {len(matches)}"
            )
        return matches[0]

    def replace_instance(self, replacement: PluginInstance) -> "BenchmarkCompilation":
        current = tuple(item for item in self.instances if item.name == replacement.name)
        if len(current) != 1 or current[0].kind != replacement.kind:
            raise ValueError("replacement must match one compiled Plugin instance")
        ordered = replacement.with_order(current[0].order)
        return BenchmarkCompilation(
            self.chassis,
            tuple(ordered if item.name == ordered.name else item for item in self.instances),
        )

    @property
    def dataset(self) -> DatasetProvider:
        return self.plugin("dataset").provider

    @property
    def selection(self) -> SelectionCompilation:
        return self.plugin("selection").provider

    @property
    def workload(self) -> WorkloadCompilation:
        return self.plugin("workload").provider

    @property
    def protocol(self) -> ProtocolProvider:
        return self.plugin("protocol").provider

    def manifest(self) -> tuple[dict[str, object], ...]:
        return tuple(item.manifest() for item in self.instances)


def compile_definition(definition: BenchmarkDefinition) -> BenchmarkCompilation:
    """Create each configured Plugin once and return the typed compilation."""

    registry = plugin_registry()
    context = DefinitionCompileContext(definition.benchmark.fact_store.database)
    instances = tuple(
        registry.create(
            registry.resolve_plugin(item.plugin).kind,
            item.plugin,
            item.config,
            context=context,
            instance_name=item.name,
            criticality=item.criticality,
        ).with_order(order)
        for order, item in enumerate(definition.plugins)
    )
    return BenchmarkCompilation(definition.benchmark, instances)


def compile_mapping(data: Mapping[str, object]) -> BenchmarkCompilation:
    if any(key in data for key in ("target", "dataset", "trials", "results", "warmup")):
        raise ValueError("legacy plugin-shaped configuration is retired; use benchmark.plugins")
    return compile_definition(BenchmarkDefinition.model_validate(data))
