from __future__ import annotations

from dataclasses import dataclass, replace
import heapq
from typing import TYPE_CHECKING

from perf_benchmark.core.runtime import RequestOutcome

from perf_benchmark.scheduling.distributions import DurationDistributionConfig, compile_distribution
from perf_benchmark.core.randomness import keyed_rng

if TYPE_CHECKING:
    from perf_benchmark.core.runtime import RequestSpec
    from perf_benchmark.engine.kernel.trial import CandidateRef


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Immutable runtime retry policy detached from configuration models."""

    max_retries: int
    reasons: tuple[str, ...]
    backoff: DurationDistributionConfig | None = None

    def __post_init__(self) -> None:
        if self.max_retries <= 0:
            raise ValueError("max_retries must be positive")
        if not self.reasons or any(not reason.strip() for reason in self.reasons):
            raise ValueError("retry reasons must not be empty")
        if len(set(self.reasons)) != len(self.reasons):
            raise ValueError("retry reasons must be unique")


@dataclass(frozen=True, slots=True)
class RequestRetryPlan:
    policy: RetryPolicy
    global_seed: int
    trial_identity: str

    def allows(self, error_code: str | None, attempt_ordinal: int) -> bool:
        return (
            attempt_ordinal >= 0
            and error_code is not None
            and error_code in self.policy.reasons
            and attempt_ordinal < self.policy.max_retries
        )

    def backoff_ns(self, logical_request_id: str, attempt_ordinal: int) -> int:
        if self.policy.backoff is None:
            return 0
        rng = keyed_rng(
            self.global_seed,
            "request-retry",
            self.trial_identity,
            logical_request_id,
            attempt_ordinal,
            "backoff",
        )
        sampled = int(compile_distribution(self.policy.backoff).sample(rng))
        if sampled < 0:
            raise ValueError("retry backoff must not be negative")
        return sampled


@dataclass(frozen=True, slots=True)
class IndependentRetry:
    candidate: "CandidateRef"
    spec: "RequestSpec"


def next_independent_attempt(
    candidate: "CandidateRef", spec: "RequestSpec", attempt_id: str
) -> IndependentRetry:
    return IndependentRetry(
        candidate,
        replace(spec, attempt_id=attempt_id, attempt_ordinal=spec.attempt_ordinal + 1),
    )


def retry_allowed(plan: RequestRetryPlan | None, completion: AttemptCompletionRef) -> bool:
    return plan is not None and plan.allows(completion.error_code, completion.attempt_ordinal)


class RetryQueue:
    def __init__(self) -> None:
        self._items: list[tuple[int, int, IndependentRetry]] = []
        self._sequence = 0

    def push(self, retry: IndependentRetry, due_ns: int) -> None:
        heapq.heappush(self._items, (due_ns, self._sequence, retry))
        self._sequence += 1

    def pop_due(self, now_ns: int, capacity: int) -> tuple[IndependentRetry, ...]:
        if capacity < 0:
            raise ValueError("retry queue capacity must not be negative")
        ready: list[IndependentRetry] = []
        while self._items and self._items[0][0] <= now_ns and len(ready) < capacity:
            ready.append(heapq.heappop(self._items)[2])
        return tuple(ready)

    def next_due(self) -> int | None:
        return self._items[0][0] if self._items else None


@dataclass(frozen=True, slots=True)
class AttemptCompletionRef:
    request_id: str
    attempt_id: str
    generation: int
    candidate: "CandidateRef"
    outcome: RequestOutcome
    error_code: str | None = None
    attempt_ordinal: int = 0
    has_next_turn: bool = False

    def __post_init__(self) -> None:
        if not self.request_id or not self.attempt_id:
            raise ValueError("retry completion identities must not be empty")
        if self.generation < 0 or self.attempt_ordinal < 0:
            raise ValueError("retry completion ordinals must not be negative")
        if not isinstance(self.outcome, RequestOutcome):
            raise TypeError("retry completion outcome must be a RequestOutcome")


@dataclass(frozen=True, slots=True)
class RetryRequest:
    completion: AttemptCompletionRef
    backoff_ns: int

    def __post_init__(self) -> None:
        if self.backoff_ns < 0:
            raise ValueError("retry backoff must not be negative")
