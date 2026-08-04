# Immutable, persistence-neutral Run Provenance facts.

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from perf_benchmark.core.errors import ResumeIdentityMismatchError
from perf_benchmark.core.plugins import copy_value

_DATASET_IDENTITY_FIELDS = (
    "source_hash", "reader_name", "adapter_name", "builder_name",
    "plugin_versions", "plugin_bindings", "raw_count", "unit_count",
)


@dataclass(frozen=True, slots=True)
class RunProvenance:
    facts: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "facts", copy_value(self.facts, frozen=True))

    def identity(self) -> Mapping[str, Any]:
        dataset = self.facts.get("dataset") or {}
        selections = self.facts.get("selection") or {}
        selected = sorted(
            (
                (
                    item.get("config_json"),
                    item.get("selected_count"),
                    item.get("selected_ids_hash"),
                    item.get("plugin_bindings"),
                )
                for item in selections.values()
            ),
            key=lambda item: json.dumps(
                copy_value(item, frozen=False), sort_keys=True, separators=(",", ":")
            ),
        )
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
        return copy_value(self.facts, frozen=False)

    def append_allocation(self, trial_id: str, allocation: Mapping[str, Any]):
        facts = self.persistence_facts()
        facts["allocation"] = {
            **(facts.get("allocation") or {}),
            trial_id: copy_value(allocation, frozen=False),
        }
        return type(self)(facts)

    def append_scheduling(self, trial_id: str, execution: str, policy: Mapping[str, Any]):
        facts = self.persistence_facts()
        scheduling = dict(facts.get("scheduling") or {})
        trial = dict(scheduling.get(trial_id) or {})
        if execution == _MEASURED:
            trial[execution] = copy_value(policy, frozen=False)
        else:
            trial.setdefault("warmup", []).append(
                {"kind": execution, **copy_value(policy, frozen=False)}
            )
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

_MEASURED = "measured"


def canonical_hash(value: Mapping[str, Any]) -> str:
    payload = json.dumps(
        copy_value(value, frozen=False),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()
