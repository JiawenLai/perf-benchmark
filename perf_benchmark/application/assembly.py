# Run-start Plugin catalog resolution and frozen ComponentGraph assembly.

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from urllib.parse import urlparse

from pydantic import BaseModel

from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.plugins import PluginBinding, PluginRegistry, PluginSpec, copy_value
from perf_benchmark.core.provenance import canonical_hash


def _validate_binding_count(
    *, slot_name: str, minimum: int, maximum: int | None, count: int
) -> None:
    if count < minimum:
        raise ValueError(f"Slot {slot_name!r} requires at least {minimum} binding(s), got {count}")
    if maximum is not None and count > maximum:
        raise ValueError(f"Slot {slot_name!r} allows at most {maximum} binding(s), got {count}")


@dataclass(frozen=True, slots=True)
class Slot:
    # One typed Plugin binding point and its cardinality contract.

    name: str
    config_path: tuple[str, ...]
    registry: PluginRegistry
    config_models: Mapping[str, type[BaseModel]]
    minimum: int = 1
    maximum: int | None = 1

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Slot name must not be empty")
        if not self.config_path or any(not part for part in self.config_path):
            raise ValueError(f"Slot {self.name!r} config path must not be empty")
        if self.registry.category != self.name:
            raise ValueError(
                f"Slot {self.name!r} requires registry category {self.name!r}, "
                f"got {self.registry.category!r}"
            )
        if self.minimum < 0:
            raise ValueError(f"Slot {self.name!r} minimum must not be negative")
        if self.maximum is not None and self.maximum < self.minimum:
            raise ValueError(f"Slot {self.name!r} maximum must not be below its minimum")
        for plugin_name, model_type in self.config_models.items():
            if model_type.model_config.get("extra") != "forbid":
                raise ValueError(
                    f"Slot {self.name!r} Plugin {plugin_name!r} config model must use "
                    "extra='forbid'"
                )
        object.__setattr__(self, "config_models", MappingProxyType(dict(self.config_models)))

    @property
    def path(self) -> str:
        return ".".join(self.config_path)

    def validate_count(self, count: int) -> None:
        _validate_binding_count(
            slot_name=self.name,
            minimum=self.minimum,
            maximum=self.maximum,
            count=count,
        )

    def binding(self, raw: Mapping[str, object], *, order: int) -> PluginBinding:
        kind = raw.get("kind")
        if not isinstance(kind, str) or not kind:
            raise ValueError(f"Slot {self.name!r} Plugin config requires non-empty kind")
        spec = self.registry.resolve(kind)
        try:
            model_type = self.config_models[kind]
        except KeyError as error:
            raise ValueError(
                f"Slot {self.name!r} Plugin {kind!r} has no strict config model"
            ) from error
        model = model_type.model_validate(dict(raw))
        return spec.binding(
            config=model.model_dump(mode="json", exclude={"kind"}),
            order=order,
        )

    def snapshot(self) -> ResolvedSlot:
        return ResolvedSlot(
            self.name,
            self.config_path,
            self.minimum,
            self.maximum,
        )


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
class ComponentGraph:
    # All resolved Plugin bindings for one Run, validated and deeply frozen.

    bindings: tuple[PluginBinding, ...]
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
            raise ValueError("ComponentGraph Slot names must be unique")
        unknown = {binding.category for binding in self.bindings}.difference(definitions)
        if unknown:
            raise ValueError(f"ComponentGraph contains unknown Slot bindings: {sorted(unknown)!r}")
        orders = tuple(binding.order for binding in self.bindings)
        if orders != tuple(range(len(self.bindings))):
            raise ValueError("ComponentGraph binding order must be contiguous from zero")
        for slot in self.slots:
            slot.validate_count(sum(binding.category == slot.name for binding in self.bindings))
        object.__setattr__(self, "_slots_by_name", MappingProxyType(definitions))

    def plugins(self, slot_name: str) -> tuple[PluginBinding, ...]:
        if slot_name not in self._slots_by_name:
            raise ValueError(f"unknown Slot {slot_name!r}")
        return tuple(binding for binding in self.bindings if binding.category == slot_name)

    def plugin(self, slot_name: str) -> PluginBinding:
        bindings = self.plugins(slot_name)
        if len(bindings) != 1:
            raise ValueError(
                f"Slot {slot_name!r} requires exactly one resolved binding, got {len(bindings)}"
            )
        return bindings[0]

    def with_slot_bindings(
        self,
        replacements: Mapping[str, Sequence[PluginBinding]],
    ) -> "ComponentGraph":
        # Return a graph view with selected Slot bindings replaced.
        replacement_categories = set(replacements)
        unknown = replacement_categories.difference(self._slots_by_name)
        if unknown:
            raise ValueError(f"unknown replacement Slot(s): {sorted(unknown)!r}")
        merged = [
            binding
            for binding in self.bindings
            if binding.category not in replacement_categories
        ]
        for category, bindings in replacements.items():
            merged.extend(bindings)
        frozen = tuple(replace(binding, order=index) for index, binding in enumerate(merged))
        return ComponentGraph(frozen, self.slots)

    def manifest(self) -> list[dict[str, object]]:
        manifest = []
        for binding in self.bindings:
            value = binding.as_dict()
            manifest.append(
                {
                    "slot": value["category"],
                    "plugin": value["name"],
                    "version": value["version"],
                    "config": value["config"],
                    "capabilities": value["capabilities"],
                    "order": value["order"],
                    "criticality": value["criticality"],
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
    component_graph: ComponentGraph
    graph_hash: str
    snapshot_hash: str
    plugin_set: tuple[Mapping[str, object], ...] = ()
    contract_bindings: tuple[Mapping[str, object], ...] = ()

    def __post_init__(self) -> None:
        if not self.graph_hash or not self.snapshot_hash:
            raise ValueError("Run Snapshot identities must not be empty")
        object.__setattr__(self, "profile", copy_value(self.profile, frozen=True))
        object.__setattr__(self, "configuration", copy_value(self.configuration, frozen=True))
        object.__setattr__(self, "plugin_set", tuple(copy_value(item, frozen=True) for item in self.plugin_set))
        object.__setattr__(self, "contract_bindings", tuple(copy_value(item, frozen=True) for item in self.contract_bindings))

    @property
    def manifest(self) -> tuple[Mapping[str, object], ...]:
        return tuple(copy_value(item, frozen=True) for item in self.component_graph.manifest())

    def with_configuration(self, configuration: Mapping[str, object]) -> "RunSnapshot":
        """Finalize identity after non-plugin resources are resolved."""
        configuration = sanitize_persisted(configuration)
        identity = {
            "profile": copy_value(self.profile, frozen=False),
            "configuration": copy_value(configuration, frozen=False),
            "component_graph": self.component_graph.manifest(),
            "plugin_set": [copy_value(item, frozen=False) for item in self.plugin_set],
            "contract_bindings": [
                copy_value(item, frozen=False) for item in self.contract_bindings
            ],
        }
        return RunSnapshot(
            profile=self.profile,
            configuration=configuration,
            component_graph=self.component_graph,
            graph_hash=self.graph_hash,
            snapshot_hash=canonical_hash(identity),
            plugin_set=self.plugin_set,
            contract_bindings=self.contract_bindings,
        )


class PluginCatalog:
    # Mutable during bootstrap, immutable after the first Run is resolved.

    def __init__(self) -> None:
        self._slots: dict[str, Slot] = {}
        self._installed: dict[tuple[str, str, str], PluginSpec] = {}
        self._allowlist: dict[tuple[str, str, str], str | None] = {}
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    def register(self, slot: Slot) -> None:
        if self._frozen:
            raise RuntimeError("Plugin catalog is frozen")
        if slot.name in self._slots:
            raise ValueError(f"duplicate Slot: {slot.name!r}")
        for registered in self._slots.values():
            if slot.config_path == registered.config_path:
                raise ValueError(f"duplicate config path: {slot.path!r}")
            shared_length = min(len(slot.config_path), len(registered.config_path))
            if slot.config_path[:shared_length] == registered.config_path[:shared_length]:
                raise ValueError(
                    f"config path conflict: {registered.path!r} overlaps {slot.path!r}"
                )
        self._slots[slot.name] = slot
        for spec in slot.registry.specs():
            key = (slot.name, spec.name, spec.version)
            if key in self._installed:
                raise ValueError(f"duplicate installed Plugin: {key!r}")
            self._installed[key] = spec

    def allowlist(
        self,
        category: str,
        name: str,
        version: str,
        *,
        content_digest: str | None = None,
    ) -> None:
        """Allow one installed plugin identity, optionally pinning its digest."""
        if self._frozen:
            raise RuntimeError("Plugin catalog is frozen")
        key = (category, name, version)
        if key not in self._installed:
            raise ValueError(f"cannot allowlist uninstalled Plugin: {key!r}")
        if content_digest is not None and not content_digest:
            raise ValueError("allowlist content digest must not be empty")
        self._allowlist[key] = content_digest

    def installed(self) -> tuple[dict[str, object], ...]:
        """Return deterministic metadata for Web/CLI catalog consumers."""
        return tuple(
            self._entry_dict(key, spec)
            for key, spec in sorted(self._installed.items())
        )

    def _entry_dict(self, key: tuple[str, str, str], spec: PluginSpec) -> dict[str, object]:
        manifest = spec.manifest
        return {
            "category": key[0],
            "name": key[1],
            "version": key[2],
            "allowlisted": key in self._allowlist or manifest is None,
            "manifest": None if manifest is None else manifest.as_dict(),
            "capabilities": dict(spec.capabilities),
        }

    def validate(self) -> None:
        """Validate installed manifests and the explicit allowlist before Runs resolve."""
        for key, spec in self._installed.items():
            manifest = spec.manifest
            if manifest is None:
                continue  # built-in code is composed by the Host, not discovered remotely
            if key not in self._allowlist:
                raise ValueError(f"Plugin is installed but not allowlisted: {key!r}")
            expected_digest = self._allowlist[key]
            if expected_digest is not None and manifest.content_digest != expected_digest:
                raise ValueError(f"Plugin content digest mismatch: {key!r}")
            if manifest.source is not None:
                parsed = urlparse(manifest.source)
                if parsed.scheme in {"http", "https", "git", "git+https", "git+ssh"}:
                    raise ValueError(f"Plugin manifest source must be local/packaged: {key!r}")
            if not manifest.provides:
                raise ValueError(f"Plugin manifest must provide a contract: {key!r}")

    def slot(self, name: str) -> Slot:
        try:
            return self._slots[name]
        except KeyError as error:
            available = ", ".join(self._slots) or "<none>"
            raise ValueError(f"unknown Slot {name!r}; available: {available}") from error

    def freeze(self) -> None:
        if self._frozen:
            return
        self.validate()
        for slot in self._slots.values():
            slot.registry.freeze()
        self._frozen = True

    def resolve(
        self, configured: Mapping[str, Mapping[str, object] | Sequence[Mapping[str, object]]]
    ) -> ComponentGraph:
        if not self._frozen:
            raise RuntimeError("Plugin catalog must freeze after bootstrap before resolving a Run")
        self._validate_config_paths(configured)
        bindings: list[PluginBinding] = []
        for slot in self._slots.values():
            values = self._configured_values(slot, self._lookup(configured, slot.config_path))
            slot.validate_count(len(values))
            for raw in values:
                bindings.append(slot.binding(raw, order=len(bindings)))
        return ComponentGraph(
            tuple(bindings), tuple(slot.snapshot() for slot in self._slots.values())
        )

    @staticmethod
    def _lookup(configured: Mapping[str, object], path: tuple[str, ...]) -> object | None:
        value: object = configured
        for part in path:
            if not isinstance(value, Mapping) or part not in value:
                return None
            value = value[part]
        return value

    def _validate_config_paths(self, configured: Mapping[str, object]) -> None:
        paths = tuple(slot.config_path for slot in self._slots.values())

        def visit(value: object, prefix: tuple[str, ...]) -> None:
            if prefix in paths:
                return
            if not isinstance(value, Mapping):
                raise ValueError(f"config path {'.'.join(prefix)!r} must be a YAML mapping")
            allowed = {
                path[len(prefix)]
                for path in paths
                if len(path) > len(prefix) and path[: len(prefix)] == prefix
            }
            for key, child in value.items():
                next_path = (*prefix, key)
                if key not in allowed:
                    raise ValueError(f"unknown config path {'.'.join(next_path)!r}")
                visit(child, next_path)

        visit(configured, ())

    @staticmethod
    def _configured_values(
        slot: Slot,
        configured: Mapping[str, object] | Sequence[Mapping[str, object]] | None,
    ) -> tuple[Mapping[str, object], ...]:
        if configured is None:
            return ()
        if slot.maximum == 1:
            if not isinstance(configured, Mapping):
                raise ValueError(
                    f"config path {slot.path!r} is a single-binding Slot and requires a YAML mapping"
                )
            return (configured,)
        if (
            isinstance(configured, Mapping)
            or not isinstance(configured, Sequence)
            or isinstance(configured, (str, bytes, bytearray))
        ):
            raise ValueError(
                f"config path {slot.path!r} is a multi-binding Slot and requires an array of tables"
            )
        else:
            values = tuple(configured)
            if not all(isinstance(value, Mapping) for value in values):
                raise ValueError(f"Slot {slot.name!r} bindings must be YAML mappings")
            return values
