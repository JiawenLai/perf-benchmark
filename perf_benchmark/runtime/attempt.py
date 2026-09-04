"""Attempt facts and bounded execution controls; no scheduling policy."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import math
from threading import Lock
from time import perf_counter_ns

from perf_benchmark.core.errors import ProtocolError
from perf_benchmark.core.models import RequestMeasurements
from perf_benchmark.pipeline.measurement import ResponseTrace


@dataclass(frozen=True, slots=True)
class AttemptPlan:
    after_outputs: int | None = None
    after_first_output_ms: float | None = None
    action: str = "cancel"
    expected_status: str | None = None
    expected_http_status: int | None = None

    def __post_init__(self):
        if self.after_outputs is not None and (
            isinstance(self.after_outputs, bool)
            or not isinstance(self.after_outputs, int)
            or self.after_outputs <= 0
        ):
            raise ValueError("after_outputs must be a positive integer")
        if self.after_first_output_ms is not None and (
            isinstance(self.after_first_output_ms, bool)
            or not isinstance(self.after_first_output_ms, (int, float))
            or not math.isfinite(self.after_first_output_ms)
            or self.after_first_output_ms < 0
        ):
            raise ValueError("after_first_output_ms must be finite and nonnegative")
        if self.after_outputs is not None and self.after_first_output_ms is not None:
            raise ValueError("choose one output trigger")
        if self.action not in {"cancel", "fail"}:
            raise ValueError("control action must be cancel or fail")
        if self.expected_status not in {None, "succeeded", "failed", "cancelled"}:
            raise ValueError("invalid expected status")
        if self.expected_http_status is not None and (
            isinstance(self.expected_http_status, bool)
            or not isinstance(self.expected_http_status, int)
            or not 100 <= self.expected_http_status <= 599
        ):
            raise ValueError("expected_http_status must be an HTTP status code")


@dataclass(frozen=True, slots=True)
class NextTurn:
    proceed: bool
    retain_partial: bool = False
    cancel_reason: str | None = None


@dataclass(slots=True)
class AttemptResult:
    turn_id: str
    attempt: int
    status: str = "succeeded"
    request: RequestMeasurements = field(default_factory=RequestMeasurements)
    usage: dict[str, int] = field(default_factory=dict)
    trace: ResponseTrace | None = None
    error: str | None = None
    error_origin: str | None = None
    fatal_error: BaseException | None = None
    retryable: bool = False
    recoverable: bool = True
    continuation_payload: bytes | None = None
    continuation_valid: bool = True
    scenario_passed: bool | None = None
    trigger_ns: int | None = None
    decision_ns: int | None = None
    applied_ns: int | None = None

    plan: AttemptPlan | None = None

    def assess(self, plan: AttemptPlan):
        self.plan = plan
        if plan.expected_status is not None or plan.expected_http_status is not None:
            self.scenario_passed = (
                self.fatal_error is None
                and (plan.expected_status is None or self.status == plan.expected_status)
                and (
                    plan.expected_http_status is None
                    or self.request.http_status == plan.expected_http_status
                )
            )

    def receive(self, decoded):
        from perf_benchmark.runtime.response import IncompleteResponse

        self.trace, self.usage = decoded.trace, decoded.content.usage
        self.continuation_payload = decoded.content.continuation_payload
        self.continuation_valid = decoded.content.continuation_valid
        self.request.output_chars = decoded.content.output_chars
        self.request.finish_reason = decoded.content.finish_reason
        self.request.output_kind = decoded.content.output_kind
        samples = decoded.trace.samples
        if samples:
            self.request.first_output_ns, self.request.last_output_ns = (
                samples[0][1],
                samples[-1][1],
            )
            self.request.output_event_count = len(samples)
        if decoded.error is not None:
            self.status, self.error_origin = "failed", "protocol"
            self.error = type(decoded.error).__name__
            self.retryable = isinstance(decoded.error, IncompleteResponse)
            if not isinstance(decoded.error, ProtocolError):
                self.fatal_error, self.error_origin = decoded.error, "tool"
        if self.status == "succeeded" and decoded.completed_ns is not None:
            self.request.response_completed_ns = decoded.completed_ns

    def apply_control(self, signal):
        if signal.reason is not None:
            self.trigger_ns, self.decision_ns = signal.trigger_ns, signal.decision_ns
            self.applied_ns = signal.applied_ns
            if self.fatal_error is None:
                self.status = "failed" if signal.action == "fail" else "cancelled"
                self.error, self.error_origin = signal.reason, signal.origin
                self.retryable = signal.action == "fail" and self.recoverable
                self.request.response_completed_ns = (
                    signal.applied_ns or self.request.response_completed_ns
                )


class AttemptSignal:
    """A worker can trigger once; the owning event loop performs the operation."""

    def __init__(self, plan: AttemptPlan):
        self.plan = plan
        self.action, self.origin = plan.action, "scenario"
        self.loop = asyncio.get_running_loop()
        self.lock = Lock()
        self.trigger_ns = self.decision_ns = self.applied_ns = None
        self.reason: str | None = None
        self.callback = None
        self.timer = None
        self.closed = False
        self.first_output = False

    def bind(self, callback):
        self.callback = callback
        if self.reason is not None:
            self._apply()

    def observe(self, count: int, received_ns: int):
        if self.closed or self.reason is not None:
            return
        if self.plan.after_outputs is not None and count >= self.plan.after_outputs:
            self.trigger("output count reached", received_ns)
        elif not self.first_output and self.plan.after_first_output_ms is not None:
            self.first_output = True
            self.loop.call_soon_threadsafe(self._arm_timer, received_ns)

    def _arm_timer(self, received_ns):
        if not self.closed and self.reason is None:
            deadline = received_ns + int(self.plan.after_first_output_ms * 1_000_000)
            delay = max(0, (deadline - perf_counter_ns()) / 1e9)
            self.timer = self.loop.call_later(delay, self.trigger, "output delay reached", deadline)

    def trigger(self, reason: str, at_ns: int | None = None, *, action=None):
        with self.lock:
            if self.closed or self.reason is not None:
                return
            if action is not None:
                self.action, self.origin = action, "client"
            self.reason = reason
            self.trigger_ns = at_ns if at_ns is not None else perf_counter_ns()
            self.decision_ns = perf_counter_ns()
        self.loop.call_soon_threadsafe(self._apply)

    def _apply(self):
        if not self.closed and self.callback is not None and self.applied_ns is None:
            self.applied_ns = perf_counter_ns()
            self.callback()

    def close(self):
        with self.lock:
            self.closed = True
        if self.timer is not None:
            self.timer.cancel()
