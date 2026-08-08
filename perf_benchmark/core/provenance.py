# Immutable, persistence-neutral Run Provenance facts.

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from perf_benchmark.core.plugins import copy_value
from perf_benchmark.core.diagnostics import sanitize_persisted


@dataclass(frozen=True, slots=True)
class RunProvenance:
    facts: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "facts", copy_value(self.facts, frozen=True))

    def persistence_facts(self) -> dict[str, Any]:
        return copy_value(self.facts, frozen=False)

    def append_allocation(self, trial_id: str, allocation: Mapping[str, Any]):
        facts = self.persistence_facts()
        facts["allocation"] = {
            **(facts.get("allocation") or {}),
            trial_id: sanitize_persisted(copy_value(allocation, frozen=False)),
        }
        return type(self)(facts)

    def append_scheduling(self, trial_id: str, execution: str, policy: Mapping[str, Any]):
        facts = self.persistence_facts()
        scheduling = dict(facts.get("scheduling") or {})
        trial = dict(scheduling.get(trial_id) or {})
        if execution == _MEASURED:
            trial[execution] = sanitize_persisted(copy_value(policy, frozen=False))
        else:
            trial.setdefault("warmup", []).append(
                {"kind": execution, **sanitize_persisted(copy_value(policy, frozen=False))}
            )
        scheduling[trial_id] = trial
        facts["scheduling"] = scheduling
        return type(self)(facts)

_MEASURED = "measured"


def canonical_hash(value: Mapping[str, Any]) -> str:
    payload = json.dumps(
        copy_value(value, frozen=False),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()
