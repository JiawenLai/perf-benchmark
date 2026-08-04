"""Complete run facts and canonical resume identity."""
from __future__ import annotations
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping
from perf_benchmark.core.errors import ResumeIdentityMismatchError
def _normalize(value):
    if isinstance(value, Mapping):
        return {str(k): _normalize(v) for k, v in sorted(value.items(), key=lambda p: str(p[0]))}
    if isinstance(value, (tuple, list)):
        return [_normalize(v) for v in value]
    return value
@dataclass(frozen=True, slots=True)
class RunProvenance:
    facts: Mapping[str, Any]
    def identity(self):
        dataset = self.facts.get("dataset") or {}
        selections = self.facts.get("selection") or {}
        selection_identity = sorted((item.get("config_json"), item.get("selected_count"), item.get("selected_ids_hash"), item.get("plugin_bindings")) for item in selections.values())
        return {
            "execution_config_hash": self.facts.get("execution_config_hash"),
            "snapshot_id": self.facts.get("snapshot_id"),
            "dataset": {key: dataset.get(key) for key in ("source_hash", "reader_name", "adapter_name", "builder_name", "plugin_versions", "plugin_bindings", "raw_count", "unit_count")},
            "selection": selection_identity,
            "component_graph_hash": self.facts.get("component_graph_hash"),
            "trial_plugins": self.facts.get("trial_plugins"),
            "scheduling_contract_version": self.facts.get("scheduling_contract_version"),
            "projection_contract_version": self.facts.get("projection_contract_version"),
            "projection_formula_version": self.facts.get("projection_formula_version"),
            "tool_version": (self.facts.get("runtime") or {}).get("tool_version"),
        }
    def identity_hash(self):
        payload = json.dumps(_normalize(self.identity()), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()
    def append(self, category, key, value):
        facts = dict(self.facts)
        group = dict(facts.get(category) or {})
        group[key] = value
        facts[category] = group
        return RunProvenance(facts)
    def append_allocation(self, trial_id, allocation):
        return self.append("allocation", trial_id, allocation)
    def append_scheduling(self, trial_id, execution, policy):
        scheduling = dict(self.facts.get("scheduling") or {})
        trial = dict(scheduling.get(trial_id) or {})
        if execution == "measured":
            trial[execution] = policy
        else:
            trial["warmup"] = [*(trial.get("warmup") or ()), {"kind": execution, **policy}]
        scheduling[trial_id] = trial
        return RunProvenance({**self.facts, "scheduling": scheduling})
    def assert_resume_compatible(self, previous):
        other = previous if isinstance(previous, RunProvenance) else RunProvenance(previous)
        if self.identity_hash() != other.identity_hash():
            raise ResumeIdentityMismatchError("run provenance identity mismatch", context={"expected": self.identity_hash(), "actual": other.identity_hash()})
