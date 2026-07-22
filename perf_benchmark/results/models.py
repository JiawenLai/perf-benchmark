from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from perf_benchmark.core.models import CriteriaLogic, MetricName

DEFAULT_REPORT_FILENAME, REPORT_POST_PROCESS_KIND, MYSQL_POST_PROCESS_KIND = (
    "perf_report.html",
    "report",
    "mysql",
)


class ReportSource(str, Enum):
    FILE = "file"
    MYSQL = "mysql"
    SQLITE = "sqlite"


@dataclass(frozen=True, slots=True)
class GoodputSummary:
    qualified: int
    rate: float
    percentage: float


@dataclass(frozen=True, slots=True)
class CriterionCheck:
    metric: str
    observed: float | None
    operator: str
    threshold: float
    passed: bool


@dataclass(frozen=True, slots=True)
class SlaSummary:
    passed: bool
    logic: CriteriaLogic
    checks: tuple[CriterionCheck, ...]


@dataclass(frozen=True, slots=True)
class MetricDistribution:
    count: int
    mean: float | None
    std: float | None
    minimum: float | None
    maximum: float | None
    p1: float | None
    p5: float | None
    p10: float | None
    p50: float | None
    p90: float | None
    p95: float | None
    p99: float | None
    # Mean after removing the lowest and highest 10% of samples. This is
    # distinct from warm-up/request filtering.
    trimmed_mean_10pct: float | None = None


@dataclass(frozen=True, slots=True)
class TrialSummary:
    total: int
    succeeded: int
    failed: int
    request_throughput: float
    session_arrival_rate: float
    output_token_throughput: float
    mean_input_tokens: float | None
    mean_output_tokens: float | None
    ttft: MetricDistribution
    e2e: MetricDistribution
    tpot: MetricDistribution
    itl: MetricDistribution
    decode_throughput: MetricDistribution
    sessions_started: int
    sessions_completed: int
    sessions_failed: int
    session_success_rate: float
    session_duration: MetricDistribution
    goodput: GoodputSummary
    sla: SlaSummary
    total_prompt_tokens: int | None = None
    total_completion_tokens: int | None = None
    total_cached_tokens: int | None = None
    mean_output_throughput: float | None = None
    total_token_throughput: float | None = None
    # Decode throughput has two useful, but different, aggregate meanings:
    # arithmetic mean of per-request throughput and the reciprocal of mean
    # TPOT (the requested harmonic-style aggregate).
    decode_throughput_harmonic_mean: float | None = None


def metric_distribution_values(
    prefix: str, distribution: MetricDistribution
) -> dict[str, float | None]:
    return {
        f"{prefix}_mean": distribution.mean,
        f"{prefix}_std": distribution.std,
        f"{prefix}_p50": distribution.p50,
        f"{prefix}_p90": distribution.p90,
        f"{prefix}_p95": distribution.p95,
        f"{prefix}_p99": distribution.p99,
    }


def trial_metric_values(summary: TrialSummary) -> dict[str, float]:
    values = {
        "request_throughput": summary.request_throughput,
        "output_token_throughput": summary.output_token_throughput,
        **metric_distribution_values("ttft", summary.ttft),
        **metric_distribution_values("e2e", summary.e2e),
        **metric_distribution_values("tpot", summary.tpot),
        **metric_distribution_values(MetricName.DECODE_THROUGHPUT, summary.decode_throughput),
    }
    return {name: value for name, value in values.items() if value is not None}
