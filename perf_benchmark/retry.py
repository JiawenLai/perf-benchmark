from __future__ import annotations

from dataclasses import dataclass, replace
import heapq
from typing import TYPE_CHECKING

from perf_benchmark.config.models import RequestRetryConfig
from perf_benchmark.core.runtime import RequestOutcome

from perf_benchmark.distributions import compile_distribution
from perf_benchmark.randomness import keyed_rng

if TYPE_CHECKING:
    from perf_benchmark.core.runtime import RequestSpec
    from perf_benchmark.engine.trial import CandidateRef


@dataclass(frozen=True, slots=True)
class RequestRetryPlan:
    policy: RequestRetryConfig
    global_seed: int
    trial_identity: str

    def allows(self, error_code: str | None, attempt_ordinal: int) -> bool:
        return (
            error_code is not None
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
        return int(compile_distribution(self.policy.backoff).sample(rng))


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
        self._items = []
        self._sequence = 0

    def push(self, retry: IndependentRetry, due_ns: int) -> None:
        heapq.heappush(self._items, (due_ns, self._sequence, retry))
        self._sequence += 1

    def pop_due(self, now_ns: int, capacity: int) -> tuple[IndependentRetry, ...]:
        ready = []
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


@dataclass(frozen=True, slots=True)
class RetryRequest:
    completion: AttemptCompletionRef
    backoff_ns: int
