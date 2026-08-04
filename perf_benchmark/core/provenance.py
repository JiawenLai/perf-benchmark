"""Immutable, persistence-neutral Run Provenance facts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from perf_benchmark.core.errors import ResumeIdentityMismatchError

_DATASET_IDENTITY_FIELDS = (
    "source_hash", "reader_name", "adapter_name", "builder_name",
    "plugin_versions", "plugin_bindings", "raw_count", "unit_count",
)


@dataclass(frozen=True, slots=True)
class RunProvenance:
    facts: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "facts", freeze(self.facts))

    def identity(self) -> Mapping[str, Any]:
        dataset = self.facts.get("dataset") or {}
        selections = self.facts.get("selection") or {}
        selected = [
            (item.get("config_json"), item.get("selected_count"),
             item.get("selected_ids_hash"), item.get("plugin_bindings"))
            for item in selections.values()
        ]
        selected.sort(key=lambda item: json.dumps(normalize(item), sort_keys=True, separators=(",", ":")))
        return {
            "execution_config_hash": self.facts.get("execution_config_hash"),
            "snapshot_id": self.facts.get("snapshot_id"),
            "dataset": {key: dataset.get(key) for key in _DATASET_IDENTITY_FIELDS},
            "selection": selected,
            "component_graph_hash": self.facts.get("component_graph_hash"),
            "trial_plugins": self.facts.get("trial_plugins"),
            "scheduling_contract_version": self.facts.get("scheduling_contract_version"),
            "projection_contract_version": self.facts.get("projection_contract_version"),
            "projection_formula_version": self.facts.get("projection_formula_version"),
            "tool_version": (self.facts.get("runtime") or {}).get("tool_version"),
        }

    def identity_hash(self) -> str:
        return canonical_hash(self.identity())

    def persistence_facts(self) -> dict[str, Any]:
        return thaw(self.facts)

    def append_allocation(self, trial_id: str, allocation: Mapping[str, Any]):
        return self._append("allocation", trial_id, allocation)

    def append_scheduling(self, trial_id: str, execution: str, policy: Mapping[str, Any]):
        facts = self.persistence_facts()
        scheduling = dict(facts.get("scheduling") or {})
        trial = dict(scheduling.get(trial_id) or {})
        if execution == _MEASURED:
            trial[execution] = thaw(policy)
        else:
            trial["warmup"] = [*(trial.get("warmup") or ()), {"kind": execution, **thaw(policy)}]
        scheduling[trial_id] = trial
        facts["scheduling"] = scheduling
        return type(self)(facts)

    def assert_resume_compatible(self, previous: RunProvenance | Mapping[str, Any]) -> None:
        other = previous if isinstance(previous, RunProvenance) else type(self)(previous)
        expected, actual = self.identity_hash(), other.identity_hash()
        if expected != actual:
            raise ResumeIdentityMismatchError(
                "resume manifest mismatch",
                context={"expected_identity": expected, "actual_identity": actual},
            )

    def _append(self, category: str, key: str, value: Mapping[str, Any]):
        facts = self.persistence_facts()
        group = dict(facts.get(category) or {})
        group[key] = thaw(value)
        facts[category] = group
        return type(self)(facts)


_MEASURED = "measured"


def canonical_hash(value: Mapping[str, Any]) -> str:
    payload = json.dumps(normalize(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def normalize(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): normalize(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (tuple, list)):
        return [normalize(item) for item in value]
    return value


def freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): freeze(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(freeze(item) for item in value)
    return value


def thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): thaw(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [thaw(item) for item in value]
    return value
