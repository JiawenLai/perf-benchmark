"""Typed payload-free identities persisted with Run execution facts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum

from perf_benchmark.core.plugins import copy_value
from perf_benchmark.core.provenance import canonical_hash
from perf_benchmark.core.diagnostics import sanitize_persisted


class RunArtifactKind(str, Enum):
    PREPARED_DATASET = "prepared-dataset"
    PREPARED_WORKLOAD = "prepared-workload"


class SchedulingExecution(str, Enum):
    MEASURED = "measured"
    REQUEST_WARMUP = "request"
    FIRST_TURN_WARMUP = "first-turn"


@dataclass(frozen=True, slots=True)
class RunProvenance:
    """Payload-free identity of the frozen Run component graph."""

    plugin_bindings: tuple[Mapping[str, object], ...]
    graph_hash: str
    profile_identity: str | None
    data_fingerprint: str
    protocol_fingerprint: str
    runtime_fingerprint: str
    global_seed: int
    identity: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.graph_hash or not self.data_fingerprint:
            raise ValueError("Run provenance identities must not be empty")
        if not self.protocol_fingerprint or not self.runtime_fingerprint:
            raise ValueError("Run provenance fingerprints must not be empty")
        if not isinstance(self.global_seed, int):
            raise TypeError("Run provenance global seed must be an integer")
        bindings = tuple(
            copy_value(sanitize_persisted(item), frozen=True) for item in self.plugin_bindings
        )
        if not all(isinstance(item, Mapping) for item in bindings):
            raise TypeError("Run provenance plugin bindings must be mappings")
        object.__setattr__(self, "plugin_bindings", bindings)
        identity_payload = {
            "plugin_bindings": [copy_value(item, frozen=False) for item in bindings],
            "graph_hash": self.graph_hash,
            "profile_identity": self.profile_identity,
            "data_fingerprint": self.data_fingerprint,
            "protocol_fingerprint": self.protocol_fingerprint,
            "runtime_fingerprint": self.runtime_fingerprint,
            "global_seed": self.global_seed,
        }
        object.__setattr__(self, "identity", canonical_hash(identity_payload))

    def as_dict(self) -> dict[str, object]:
        return {
            "plugin_bindings": [copy_value(item, frozen=False) for item in self.plugin_bindings],
            "graph_hash": self.graph_hash,
            "profile_identity": self.profile_identity,
            "data_fingerprint": self.data_fingerprint,
            "protocol_fingerprint": self.protocol_fingerprint,
            "runtime_fingerprint": self.runtime_fingerprint,
            "global_seed": self.global_seed,
            "identity": self.identity,
        }


@dataclass(frozen=True, slots=True)
class RunArtifactFacts:
    kind: RunArtifactKind
    identity: str
    selected_ids_hash: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", RunArtifactKind(self.kind))
        if not self.identity:
            raise ValueError("Run artifact identity must not be empty")
        if self.kind is RunArtifactKind.PREPARED_WORKLOAD:
            if not self.selected_ids_hash:
                raise ValueError(f"{self.kind.value} artifacts require a selected ID hash")


@dataclass(frozen=True, slots=True)
class RunFacts:
    prepared_dataset_identity: str
    route_facts: Mapping[str, object]
    component_graph_hash: str
    diagnostics: Mapping[str, object]
    population: Mapping[str, int] = field(default_factory=dict)
    artifacts: tuple[RunArtifactFacts, ...] = ()
    provenance: RunProvenance | None = None

    def __post_init__(self) -> None:
        if not (self.prepared_dataset_identity and self.component_graph_hash):
            raise ValueError("Run fact identities must not be empty")
        if not all(
            isinstance(value, Mapping)
            for value in (self.route_facts, self.diagnostics, self.population)
        ):
            raise TypeError("Run facts mappings must be Mapping instances")
        if any(not name or not isinstance(count, int) or count < 0 for name, count in self.population.items()):
            raise ValueError("Run population facts require non-negative named counts")
        if not all(isinstance(artifact, RunArtifactFacts) for artifact in self.artifacts):
            raise TypeError("Run artifacts must be RunArtifactFacts instances")
        artifact_keys = [(artifact.kind, artifact.identity) for artifact in self.artifacts]
        if len(set(artifact_keys)) != len(artifact_keys):
            raise ValueError("Run artifact identities must be unique per kind")
        dataset_artifacts = [
            artifact
            for artifact in self.artifacts
            if artifact.kind is RunArtifactKind.PREPARED_DATASET
        ]
        if len(dataset_artifacts) != 1 or dataset_artifacts[0].identity != self.prepared_dataset_identity:
            raise ValueError("Run facts require one matching prepared-dataset artifact")
        object.__setattr__(self, "route_facts", copy_value(self.route_facts, frozen=True))
        object.__setattr__(self, "diagnostics", copy_value(self.diagnostics, frozen=True))
        object.__setattr__(self, "population", copy_value(self.population, frozen=True))
        object.__setattr__(self, "artifacts", tuple(self.artifacts))
        if self.provenance is not None and not isinstance(self.provenance, RunProvenance):
            raise TypeError("Run provenance must be a RunProvenance value")


@dataclass(frozen=True, slots=True)
class SchedulingFacts:
    execution: SchedulingExecution
    contract_version: str
    policy: Mapping[str, object]
    policy_hash: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "execution", SchedulingExecution(self.execution))
        if not self.contract_version:
            raise ValueError("Scheduling contract version must not be empty")
        if not isinstance(self.policy, Mapping):
            raise TypeError("Scheduling policy must be a Mapping")
        object.__setattr__(self, "policy", copy_value(self.policy, frozen=True))


@dataclass(frozen=True, slots=True)
class TrialAllocationFacts:
    allocation_hash: str
    warmup_rank_start: int | None
    warmup_rank_count: int
    warmup_ids_hash: str | None
    measured_rank_start: int | None
    measured_rank_count: int
    measured_ids_hash: str | None

    def __post_init__(self) -> None:
        if not self.allocation_hash:
            raise ValueError("Allocation identity must not be empty")
        if self.warmup_rank_count < 0 or self.measured_rank_count < 0:
            raise ValueError("Allocation counts must not be negative")
        for name, start in (
            ("warmup", self.warmup_rank_start),
            ("measured", self.measured_rank_start),
        ):
            if start is not None and start < 0:
                raise ValueError(f"{name} allocation rank start must not be negative")
        if self.warmup_rank_count and self.warmup_rank_start is None:
            raise ValueError("warmup allocation requires a rank start")
        if self.measured_rank_count and self.measured_rank_start is None:
            raise ValueError("measured allocation requires a rank start")
        if self.warmup_rank_count and not self.warmup_ids_hash:
            raise ValueError("warmup allocation requires an ID hash")
        if self.measured_rank_count and not self.measured_ids_hash:
            raise ValueError("measured allocation requires an ID hash")
        if (
            self.warmup_rank_start is not None
            and self.measured_rank_start is not None
            and self.warmup_rank_start + self.warmup_rank_count > self.measured_rank_start
        ):
            raise ValueError("warmup and measured allocations must not overlap")


@dataclass(frozen=True, slots=True)
class TrialFacts:
    selection_id: str
    prepared_dataset_identity: str
    prepared_workload_identity: str
    selected_ids_hash: str
    selection_policy_identity: str
    selection_diagnostics: tuple[Mapping[str, object], ...]
    input_condition: object
    output_tokens: int | None
    eligible_count: int
    required_units: int
    allocation: TrialAllocationFacts
    workload_view: str = "request"
    context_mode: str = "recorded-snapshot"
    turn_shape: str = "recorded-snapshot"
    selection_policy: Mapping[str, object] = field(default_factory=dict)
    selection_demand: Mapping[str, object] = field(default_factory=dict)
    candidate_token_index_identity: str | None = None
    population: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        identities = (
            self.selection_id,
            self.prepared_dataset_identity,
            self.prepared_workload_identity,
            self.selected_ids_hash,
            self.selection_policy_identity,
        )
        if not all(identities):
            raise ValueError("Trial artifact and policy identities must not be empty")
        if self.eligible_count < 0 or self.required_units < 0:
            raise ValueError("Trial candidate counts must not be negative")
        if self.output_tokens is not None and self.output_tokens < 0:
            raise ValueError("Trial output token count must not be negative")
        if not all(isinstance(item, Mapping) for item in self.selection_diagnostics):
            raise TypeError("Selection diagnostics must be Mapping instances")
        if self.workload_view not in {"request", "session"}:
            raise ValueError("Trial Workload View must be request or session")
        if self.context_mode not in {"recorded-snapshot", "live-text-continuation"}:
            raise ValueError("Trial Context mode is invalid")
        if not self.turn_shape:
            raise ValueError("Trial Turn shape must not be empty")
        if not isinstance(self.selection_policy, Mapping) or not isinstance(
            self.selection_demand, Mapping
        ) or not isinstance(self.population, Mapping):
            raise TypeError("Trial provenance mappings must be Mapping instances")
        if any(not name or not isinstance(count, int) or count < 0 for name, count in self.population.items()):
            raise ValueError("Trial population facts require non-negative named counts")
        object.__setattr__(self, "input_condition", copy_value(self.input_condition, frozen=True))
        object.__setattr__(
            self,
            "selection_diagnostics",
            tuple(copy_value(item, frozen=True) for item in self.selection_diagnostics),
        )
        object.__setattr__(self, "selection_policy", copy_value(self.selection_policy, frozen=True))
        object.__setattr__(self, "selection_demand", copy_value(self.selection_demand, frozen=True))
        object.__setattr__(self, "population", copy_value(self.population, frozen=True))


@dataclass(frozen=True, slots=True)
class SessionRuntimeFacts:
    trial_session_supply: int
    active_session_capacity: int
    supply_exhausted: bool
    capacity_shortfall: bool

    def __post_init__(self) -> None:
        if self.trial_session_supply < 0 or self.active_session_capacity < 0:
            raise ValueError("Session runtime counts must not be negative")
