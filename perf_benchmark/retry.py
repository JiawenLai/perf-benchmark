from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from perf_benchmark.config.models import RequestRetryConfig
from perf_benchmark.core.runtime import RequestOutcome

from perf_benchmark.distributions import compile_distribution
from perf_benchmark.randomness import keyed_rng

if TYPE_CHECKING:
    from perf_benchmark.core.runtime import RequestSpec
    from perf_benchmark.engine.trial import CandidateRef, SchedulingCommand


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


def retry_allowed(
    command: "SchedulingCommand",
    plan: RequestRetryPlan | None,
    completion: AttemptCompletionRef,
) -> bool:
    return not isinstance(command, RetryRequest) or (
        plan is not None and plan.allows(completion.error_code, completion.attempt_ordinal)
    )
