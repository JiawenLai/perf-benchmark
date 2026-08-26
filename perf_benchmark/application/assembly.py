# Run-start Plugin resolution and frozen PluginGraph assembly.

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.freeze import copy_value
from perf_benchmark.plugins.catalog import PluginActivation
from perf_benchmark.core.provenance import canonical_hash


def _validate_binding_count(
    *, slot_name: str, minimum: int, maximum: int | None, count: int
) -> None:
    if count < minimum:
        raise ValueError(f"Slot {slot_name!r} requires at least {minimum} binding(s), got {count}")
    if maximum is not None and count > maximum:
        raise ValueError(f"Slot {slot_name!r} allows at most {maximum} binding(s), got {count}")


@dataclass(frozen=True, slots=True)
class ResolvedSlot:
    # Registry-free Slot contract retained by a resolved Run graph.

    name: str
    config_path: tuple[str, ...]
    minimum: int
    maximum: int | None

    def validate_count(self, count: int) -> None:
        _validate_binding_count(
            slot_name=self.name,
            minimum=self.minimum,
            maximum=self.maximum,
            count=count,
        )


@dataclass(frozen=True, slots=True)
class PluginGraph:
    # All resolved Plugin bindings for one Run, validated and deeply frozen.

    bindings: tuple[PluginActivation, ...]
    slots: tuple[ResolvedSlot, ...] = ()
    _slots_by_name: Mapping[str, ResolvedSlot] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.slots:
            categories = tuple(dict.fromkeys(binding.category for binding in self.bindings))
            inferred = tuple(
                ResolvedSlot(
                    category,
                    (category,),
                    sum(binding.category == category for binding in self.bindings),
                    sum(binding.category == category for binding in self.bindings),
                )
                for category in categories
            )
            object.__setattr__(self, "slots", inferred)
        definitions = {slot.name: slot for slot in self.slots}
        if len(definitions) != len(self.slots):
            raise ValueError("PluginGraph Slot names must be unique")
        unknown = {binding.category for binding in self.bindings}.difference(definitions)
        if unknown:
            raise ValueError(f"PluginGraph contains unknown Slot bindings: {sorted(unknown)!r}")
        orders = tuple(binding.order for binding in self.bindings)
        if orders != tuple(range(len(self.bindings))):
            raise ValueError("PluginGraph binding order must be contiguous from zero")
        for slot in self.slots:
            slot.validate_count(sum(binding.category == slot.name for binding in self.bindings))
        object.__setattr__(self, "_slots_by_name", MappingProxyType(definitions))

    def plugins(self, slot_name: str) -> tuple[PluginActivation, ...]:
        if slot_name not in self._slots_by_name:
            raise ValueError(f"unknown Slot {slot_name!r}")
        return tuple(binding for binding in self.bindings if binding.category == slot_name)

    def plugin(self, slot_name: str) -> PluginActivation:
        bindings = self.plugins(slot_name)
        if len(bindings) != 1:
            raise ValueError(
                f"Slot {slot_name!r} requires exactly one resolved binding, got {len(bindings)}"
            )
        return bindings[0]

    def with_slot_bindings(
        self,
        replacements: Mapping[str, Sequence[PluginActivation]],
    ) -> "PluginGraph":
        # Return a graph view with selected Slot bindings replaced.
        replacement_categories = set(replacements)
        unknown = replacement_categories.difference(self._slots_by_name)
        if unknown:
            raise ValueError(f"unknown replacement Slot(s): {sorted(unknown)!r}")
        merged = [
            binding for binding in self.bindings if binding.category not in replacement_categories
        ]
        for category, bindings in replacements.items():
            merged.extend(bindings)
        frozen = tuple(replace(binding, order=index) for index, binding in enumerate(merged))
        return PluginGraph(frozen, self.slots)

    def manifest(self) -> list[dict[str, object]]:
        manifest = []
        for binding in self.bindings:
            manifest.append(
                {
                    "slot": binding.category,
                    "plugin": binding.name,
                    "version": binding.version,
                    "config": sanitize_persisted(copy_value(binding.config, frozen=False)),
                    "capabilities": copy_value(binding.capabilities, frozen=False),
                    "order": binding.order,
                    "criticality": binding.criticality,
                }
            )
        return manifest

    def manifest_hash(self) -> str:
        return hashlib.sha256(
            json.dumps(
                self.manifest(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class RunSnapshot:
    """Immutable Run-start identity and resolved execution graph.

    The snapshot is deliberately registry-free: a running Run retains the
    resolved bindings and normalized configuration even if the control plane
    later installs or configures another plugin.
    """

    profile: Mapping[str, object] | None
    configuration: Mapping[str, object]
    plugin_graph: PluginGraph
    graph_hash: str
    snapshot_hash: str
    plugin_set: tuple[Mapping[str, object], ...] = ()
    contract_bindings: tuple[Mapping[str, object], ...] = ()

    def __post_init__(self) -> None:
        if not self.graph_hash or not self.snapshot_hash:
            raise ValueError("Run Snapshot identities must not be empty")
        object.__setattr__(self, "profile", copy_value(self.profile, frozen=True))
        object.__setattr__(self, "configuration", copy_value(self.configuration, frozen=True))
        object.__setattr__(
            self, "plugin_set", tuple(copy_value(item, frozen=True) for item in self.plugin_set)
        )
        object.__setattr__(
            self,
            "contract_bindings",
            tuple(copy_value(item, frozen=True) for item in self.contract_bindings),
        )

    @property
    def manifest(self) -> tuple[Mapping[str, object], ...]:
        return tuple(copy_value(item, frozen=True) for item in self.plugin_graph.manifest())

    def with_configuration(self, configuration: Mapping[str, object]) -> "RunSnapshot":
        """Finalize identity after non-plugin resources are resolved."""
        configuration = sanitize_persisted(configuration)
        identity = {
            "profile": copy_value(self.profile, frozen=False),
            "configuration": copy_value(configuration, frozen=False),
            "plugin_graph": self.plugin_graph.manifest(),
            "plugin_set": [copy_value(item, frozen=False) for item in self.plugin_set],
            "contract_bindings": [
                copy_value(item, frozen=False) for item in self.contract_bindings
            ],
        }
        return RunSnapshot(
            profile=self.profile,
            configuration=configuration,
            plugin_graph=self.plugin_graph,
            graph_hash=self.graph_hash,
            snapshot_hash=canonical_hash(identity),
            plugin_set=self.plugin_set,
            contract_bindings=self.contract_bindings,
        )
