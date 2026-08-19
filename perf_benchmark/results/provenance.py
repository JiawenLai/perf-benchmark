"""Immutable Run provenance identity shared by persisted fact models."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from perf_benchmark.core.diagnostics import sanitize_persisted
from perf_benchmark.core.plugins import copy_value
from perf_benchmark.core.provenance import canonical_hash


@dataclass(frozen=True, slots=True)
class RunProvenance:
    plugin_bindings: tuple[Mapping[str, object], ...]
    graph_hash: str
    profile_identity: str | None
    data_fingerprint: str
    protocol_fingerprint: str
    runtime_fingerprint: str
    global_seed: int
    contract_bindings: tuple[Mapping[str, object], ...] = ()
    cancellation_policy: Mapping[str, object] | None = None
    retry_policy: Mapping[str, object] | None = None
    identity: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.graph_hash or not self.data_fingerprint:
            raise ValueError("Run provenance identities must not be empty")
        if not self.protocol_fingerprint or not self.runtime_fingerprint:
            raise ValueError("Run provenance fingerprints must not be empty")
        if not isinstance(self.global_seed, int):
            raise TypeError("Run provenance global seed must be an integer")
        bindings = tuple(copy_value(sanitize_persisted(item), frozen=True) for item in self.plugin_bindings)
        if not all(isinstance(item, Mapping) for item in bindings):
            raise TypeError("Run provenance plugin bindings must be mappings")
        contracts = tuple(
            copy_value(sanitize_persisted(item), frozen=True)
            for item in self.contract_bindings
        )
        if not all(isinstance(item, Mapping) for item in contracts):
            raise TypeError("Run provenance Contract Bindings must be mappings")
        object.__setattr__(self, "plugin_bindings", bindings)
        object.__setattr__(self, "contract_bindings", contracts)
        if self.cancellation_policy is not None:
            if not isinstance(self.cancellation_policy, Mapping):
                raise TypeError("Cancellation policy provenance must be a Mapping")
            object.__setattr__(
                self,
                "cancellation_policy",
                copy_value(sanitize_persisted(self.cancellation_policy), frozen=True),
            )
        if self.retry_policy is not None:
            if not isinstance(self.retry_policy, Mapping):
                raise TypeError("Retry policy provenance must be a Mapping")
            object.__setattr__(
                self,
                "retry_policy",
                copy_value(sanitize_persisted(self.retry_policy), frozen=True),
            )
        identity_payload = {
            "plugin_bindings": [copy_value(item, frozen=False) for item in bindings],
            "contract_bindings": [copy_value(item, frozen=False) for item in contracts],
            "graph_hash": self.graph_hash,
            "profile_identity": self.profile_identity,
            "data_fingerprint": self.data_fingerprint,
            "protocol_fingerprint": self.protocol_fingerprint,
            "runtime_fingerprint": self.runtime_fingerprint,
            "global_seed": self.global_seed,
            "cancellation_policy": copy_value(self.cancellation_policy, frozen=False),
            "retry_policy": copy_value(self.retry_policy, frozen=False),
        }
        object.__setattr__(self, "identity", canonical_hash(identity_payload))

    def as_dict(self) -> dict[str, object]:
        return {
            "plugin_bindings": [copy_value(item, frozen=False) for item in self.plugin_bindings],
            "contract_bindings": [copy_value(item, frozen=False) for item in self.contract_bindings],
            "graph_hash": self.graph_hash,
            "profile_identity": self.profile_identity,
            "data_fingerprint": self.data_fingerprint,
            "protocol_fingerprint": self.protocol_fingerprint,
            "runtime_fingerprint": self.runtime_fingerprint,
            "global_seed": self.global_seed,
            "cancellation_policy": copy_value(self.cancellation_policy, frozen=False),
            "retry_policy": copy_value(self.retry_policy, frozen=False),
            "identity": self.identity,
        }
