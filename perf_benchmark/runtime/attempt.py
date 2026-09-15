"""Bounded Attempt controls and result-application support."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from threading import Lock
from time import perf_counter_ns

from perf_benchmark.core.errors import ProtocolError
from perf_benchmark.pipeline.contracts.executor import (
    AttemptPlan,
    AttemptResult,
)
from perf_benchmark.runtime.response import IncompleteResponse


def assess_result(result: AttemptResult, plan: AttemptPlan) -> None:
    result.plan = plan
    if plan.expected_status is not None or plan.expected_http_status is not None:
        result.scenario_passed = (
            result.fatal_error is None
            and (plan.expected_status is None or result.status == plan.expected_status)
            and (
                plan.expected_http_status is None
                or result.request.http_status == plan.expected_http_status
            )
        )


def receive_result(result: AttemptResult, decoded) -> None:
    result.trace, result.usage = decoded.trace, decoded.content.usage
    result.continuation_payload = decoded.content.continuation_payload
    result.continuation_valid = decoded.content.continuation_valid
    result.request.output_chars = decoded.content.output_chars
    result.request.finish_reason = decoded.content.finish_reason
    result.request.output_kind = decoded.content.output_kind
    samples = decoded.trace.samples
    if samples:
        result.request.first_output_ns, result.request.last_output_ns = (
            samples[0][1],
            samples[-1][1],
        )
        result.request.output_event_count = len(samples)
    if decoded.error is not None:
        result.status, result.error_origin = "failed", "protocol"
        result.error = type(decoded.error).__name__
        result.retryable = isinstance(decoded.error, IncompleteResponse)
        if not isinstance(decoded.error, ProtocolError):
            result.fatal_error, result.error_origin = decoded.error, "tool"
    if result.status == "succeeded" and decoded.completed_ns is not None:
        result.request.response_completed_ns = decoded.completed_ns


def apply_control(result: AttemptResult, signal: AttemptSignal) -> None:
    if signal.reason is None:
        return
    result.trigger_ns, result.decision_ns = signal.trigger_ns, signal.decision_ns
    result.applied_ns = signal.applied_ns
    if result.fatal_error is None:
        result.status = "failed" if signal.action == "fail" else "cancelled"
        result.error, result.error_origin = signal.reason, signal.origin
        result.retryable = signal.action == "fail" and result.recoverable
        result.request.response_completed_ns = (
            signal.applied_ns or result.request.response_completed_ns
        )


class AttemptSignal:
    trigger_ns: int | None
    decision_ns: int | None
    applied_ns: int | None
    """A worker can trigger once; the owning event loop performs the operation."""

    def __init__(self, plan: AttemptPlan):
        self.plan = plan
        self.action, self.origin = plan.action, "scenario"
        self.loop = asyncio.get_running_loop()
        self.lock = Lock()
        self.trigger_ns = self.decision_ns = self.applied_ns = None
        self.reason: str | None = None
        self.callback = None
        self.started_callback: Callable[[int], None] | None = None
        self.timer = None
        self.closed = False
        self.first_output = False

    def bind(self, callback) -> None:
        self.callback = callback
        if self.reason is not None:
            self._apply()

    def observe(self, count: int, received_ns: int) -> None:
        if self.closed or self.reason is not None:
            return
        if self.plan.after_outputs is not None and count >= self.plan.after_outputs:
            self.trigger("output count reached", received_ns)
        elif not self.first_output and self.plan.after_first_output_ms is not None:
            self.first_output = True
            self.loop.call_soon_threadsafe(self._arm_timer, received_ns)

    def _arm_timer(self, received_ns: int) -> None:
        if not self.closed and self.reason is None:
            assert self.plan.after_first_output_ms is not None
            deadline = received_ns + int(self.plan.after_first_output_ms * 1_000_000)
            delay = max(0, (deadline - perf_counter_ns()) / 1e9)
            self.timer = self.loop.call_later(
                delay, self.trigger, "output delay reached", deadline
            )

    def trigger(
        self,
        reason: str,
        at_ns: int | None = None,
        *,
        action: str | None = None,
    ) -> None:
        with self.lock:
            if self.closed or self.reason is not None:
                return
            if action is not None:
                self.action, self.origin = action, "client"
            self.reason = reason
            self.trigger_ns = at_ns if at_ns is not None else perf_counter_ns()
            self.decision_ns = perf_counter_ns()
        self.loop.call_soon_threadsafe(self._apply)

    def _apply(self) -> None:
        if not self.closed and self.callback is not None and self.applied_ns is None:
            self.applied_ns = perf_counter_ns()
            self.callback()

    def close(self) -> None:
        with self.lock:
            self.closed = True
        if self.timer is not None:
            self.timer.cancel()
