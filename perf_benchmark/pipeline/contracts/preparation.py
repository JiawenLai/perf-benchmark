"""Application-owned preparation, awaited by the Trial Host before measurement."""
from dataclasses import dataclass, field
from typing import Protocol

from perf_benchmark.pipeline.contracts.scheduler import EffectiveTrial
from perf_benchmark.runtime.cancellation import CancellationToken


@dataclass(frozen=True, slots=True)
class PreparationUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    input_observed_requests: int = 0
    output_observed_requests: int = 0


@dataclass(frozen=True, slots=True)
class CacheWarmupDestinationFact:
    name: str
    replica: str | None = None
    planned_requests: int | None = None
    attempted_requests: int = 0
    succeeded_requests: int = 0
    covered_inputs: int = 0


@dataclass(frozen=True, slots=True)
class CacheWarmupFact:
    status: str
    source: str
    selected_sessions: int | None = None
    planned_requests: int | None = None
    attempted_requests: int = 0
    succeeded_requests: int = 0
    prefix_tokens: int | None = None
    max_output_tokens: int | None = None
    target_scope: str = "initial_cycle_0"
    input_evidence: str | None = None
    backend_verification: str = "unverified"
    failure_reason: str | None = None
    input_count: int | None = None
    output_policy: str = "preserve"
    routing_mode: str = "shared_endpoint"
    routing_fingerprint: str | None = None
    repeats: int = 1
    concurrency: int = 1
    request_limit: int = 10000
    dispatch_order: str = "repeat_input_destination"
    destinations: tuple[CacheWarmupDestinationFact, ...] = ()
    actual_route_verification: str = "unverified"
    duration_ms: float | None = None
    completed_ns: int | None = None
    formal_start_delay_ms: float | None = None
    usage: PreparationUsage = field(default_factory=PreparationUsage)


@dataclass(frozen=True, slots=True)
class PreparationFact:
    adapter: str
    planned_requests: int
    succeeded_requests: int
    cache_state: str
    quality_status: str = "unverified"
    failure_reason: str | None = None
    cache_warmup: CacheWarmupFact | None = None
    cleanup_failure_reason: str | None = None
    attempted_requests: int = 0
    duration_ms: float | None = None
    planning_duration_ms: float | None = None
    service_duration_ms: float | None = None
    cleanup_duration_ms: float | None = None
    service_usage: PreparationUsage = field(default_factory=PreparationUsage)


class TrialPreparation(Protocol):
    async def prepare(self, trial: EffectiveTrial, cancellation: CancellationToken,
                      corpus: object, executor: object) -> PreparationFact: ...
