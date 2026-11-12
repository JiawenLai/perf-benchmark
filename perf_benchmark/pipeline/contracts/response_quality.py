"""Immutable answer-quality facts; no response or model-generated prose."""
from dataclasses import dataclass
import math
import re


QUALITY_STATUSES = ("pass", "fail", "inconclusive", "not_applicable", "error")
QUALITY_REASONS = frozenset({
    "repetition_suspected", "unexpected_script", "control_characters", "invalid_encoding",
    "incoherent", "mixed_unexpected_text", "partial_response", "no_text", "non_text_output",
    "response_too_large", "memory_budget_exhausted", "multiple_candidates", "ambiguous_answer",
    "response_incomplete", "queue_full", "disk_budget_exhausted", "spool_write_failed",
    "spool_delete_failed", "worker_exited", "judge_timeout", "judge_http_error", "invalid_verdict",
    "queue_timeout", "drain_timeout", "cancelled", "execution_error", "capture_unavailable",
})


def _identity_text(value, name, *, limit=1024):
    if not isinstance(value, str) or not value or len(value) > limit:
        raise ValueError(f"invalid quality {name}")


def _count(value, name):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError(f"quality {name} must be a nonnegative int64")


@dataclass(frozen=True, slots=True)
class QualityIdentity:
    run_id: str
    trial_id: str
    session_id: str
    turn_id: str
    attempt_no: int

    def __post_init__(self):
        for name in ("run_id", "trial_id", "session_id", "turn_id"):
            _identity_text(getattr(self, name), name)
        _count(self.attempt_no, "attempt_no")
        if self.attempt_no == 0:
            raise ValueError("quality attempt_no must be positive")


@dataclass(frozen=True, slots=True)
class ResponseQualityFact:
    identity: QualityIdentity
    checker_id: str
    checker_version: str
    config_fingerprint: str
    status: str
    complete: bool
    input_chars: int
    checked_chars: int
    reason_codes: tuple[str, ...]
    started_ns: int
    finished_ns: int
    judge_model: str | None = None
    score: float | None = None

    def __post_init__(self):
        if not isinstance(self.identity, QualityIdentity):
            raise TypeError("quality fact requires a QualityIdentity")
        if self.checker_id not in {"rules", "judge"}:
            raise ValueError("unknown quality checker")
        _identity_text(self.checker_version, "checker_version", limit=128)
        if not isinstance(self.config_fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", self.config_fingerprint):
            raise ValueError("quality configuration fingerprint must be SHA256")
        if self.status not in QUALITY_STATUSES or type(self.complete) is not bool:
            raise ValueError("invalid quality status or completeness")
        for name in ("input_chars", "checked_chars", "started_ns", "finished_ns"):
            _count(getattr(self, name), name)
        if self.checked_chars > self.input_chars or self.finished_ns < self.started_ns:
            raise ValueError("inconsistent quality coverage or timing")
        if self.complete and self.checked_chars != self.input_chars:
            raise ValueError("complete quality check must cover the entire answer")
        if self.status == "pass" and not self.complete:
            raise ValueError("partial quality checks cannot pass")
        if self.status in {"error", "not_applicable"} and self.complete:
            raise ValueError("unexecuted quality checks cannot be complete")
        if not isinstance(self.reason_codes, (tuple, list)) or any(reason not in QUALITY_REASONS for reason in self.reason_codes):
            raise ValueError("quality reasons must be finite reason codes")
        object.__setattr__(self, "reason_codes", tuple(sorted(set(self.reason_codes))))
        if self.judge_model is not None:
            _identity_text(self.judge_model, "judge_model", limit=256)
        if self.score is not None and (type(self.score) not in (int, float)
                or not math.isfinite(self.score) or not 0 <= self.score <= 1):
            raise ValueError("quality score must be finite and between zero and one")


@dataclass(frozen=True, slots=True)
class QualitySummary:
    checker_id: str
    checker_version: str
    config_fingerprint: str
    expected_count: int
    recorded_count: int
    complete_count: int
    pass_count: int
    fail_count: int
    inconclusive_count: int
    not_applicable_count: int
    error_count: int
    missing_count: int
    unmatched_count: int
    input_chars: int
    checked_chars: int
    duration_ns: int
    reason_counts: tuple[tuple[str, int], ...]
    judge_model: str | None = None
