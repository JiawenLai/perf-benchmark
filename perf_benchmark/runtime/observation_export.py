"""Observation-process consumers. Import this module only in the observer."""

import asyncio
from collections import deque
from collections.abc import Mapping
import math
from time import monotonic
from typing import TypeGuard

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.trace import SpanContext, SpanKind, Status, StatusCode, TraceFlags
from prometheus_client import Counter, Gauge, Histogram

from perf_benchmark.core.observation import ClockAnchor, TraceContext

from perf_benchmark.pipeline.contracts.results import (
    AttemptResultRecord,
    MeasurementRecord,
    MetricPoint,
    RunRecord,
    TrialResultRecord,
    TurnResultRecord,
)

PREFIX = "perf_benchmark_"
BUCKETS = tuple(0.0001 * 2**k for k in range(21))


class Telemetry:
    def __init__(self, registry):
        self.ready = Gauge(PREFIX + "observer_ready", "Caught up to committed results", registry=registry)
        self.replay = Gauge(PREFIX + "observer_replay", "Standalone replay, not a live completion clock", registry=registry)
        self.progress = Gauge(PREFIX + "observer_sequence", "Committed read progress", registry=registry)
        self.backlog = Gauge(PREFIX + "observer_backlog", "Unread change records", registry=registry)
        self.updated = Gauge(PREFIX + "observer_updated_unixtime", "Last successful read", registry=registry)
        self.available = Gauge(PREFIX + "trace_available", "Persisted Trace context available", registry=registry)
        self.status = Gauge(PREFIX + "status", "Latest recorded lifecycle state", ["run", "trial", "scope", "status"], registry=registry)
        labels = ["run", "trial", "scope", "status"]
        self.requests = Counter(PREFIX + "completed", "Committed terminal records", labels, registry=registry)
        self.histograms = {name: Histogram(
            PREFIX + name + ("_seconds_per_token" if name == "tpot" else "_seconds"),
            "Completed available samples; arrival at observer, not request completion time", labels,
            buckets=BUCKETS, registry=registry,
        ) for name in ("ttft", "tpot", "e2e")}
        self.missing = Counter(PREFIX + "unavailable", "Unavailable request metric", labels + ["metric"], registry=registry)
        final_labels = [
            "run", "scope", "scope_id", "window", "metric", "statistic", "unit",
        ]
        self.final = Gauge(PREFIX + "metric_value", "Authoritative final metric point", final_labels, registry=registry)
        self.final_available = Gauge(PREFIX + "metric_available", "Final point availability", final_labels, registry=registry)
        self.dropped = Counter(PREFIX + "trace_dropped", "Unexported spans; replay available", ["reason"], registry=registry)
        self.failures = Counter(PREFIX + "trace_export_failures", "OTLP export failures", registry=registry)
        self.sampled_out = Counter(PREFIX + "trace_sampled_out", "Intentional summary sampling", ["reason"], registry=registry)
        self.resources = Gauge(PREFIX + "resource", "Process and writer diagnostic sample", ["process", "metric"], registry=registry)
        self.retire = {}
        self.groups = set()

    def retire_trials(self):
        for trial, deadline in tuple(self.retire.items()):
            if deadline is None:
                self.retire[trial] = monotonic() + 10
                continue
            if monotonic() < deadline:
                continue
            for labels in tuple(self.groups):
                if labels[1] == trial:
                    for histogram in self.histograms.values():
                        histogram.remove(*labels)
                    self.requests.remove(*labels)
                    for metric in self.histograms:
                        self.missing.remove(*labels, metric)
                    self.groups.remove(labels)
            del self.retire[trial]


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


class TraceBuilder:
    def __init__(self, slow_seconds):
        self.clock = None
        self.formula_version = None
        self.slow_seconds = slow_seconds
        self.resource = Resource.create({"service.name": "perf-benchmark"})

    def build(self, row: TurnResultRecord | AttemptResultRecord, run_id: str, trial_id: str):
        scope = "turn" if isinstance(row, TurnResultRecord) else "attempt"
        request = row.measurements["request"] if isinstance(row, TurnResultRecord) else row.measurements
        if self.clock is None or not request.get("trace_context"):
            return None
        trace = TraceContext(**request["trace_context"])
        metrics = row.metrics
        e2e = metrics.get("e2e", {}).get("statistics", {}).get("value")
        reason = (
            "error" if row.status in {"failed", "cancelled"} else
            "retry" if request["attempts"] > 1 else "head" if trace.sampled else
            "slow" if metrics.get("e2e", {}).get("unit") == "s" and _number(e2e) and e2e >= self.slow_seconds else None
        )
        if reason is None:
            return None
        start, end = request["started_ns"], request.get("result_ready_ns")
        if isinstance(row, TurnResultRecord):
            measurement = row.measurements
            start = measurement["total_started_ns"] or measurement["lifecycle"]["started_ns"]
            end = measurement["lifecycle"]["completed_ns"]
        else:
            start = start or request["admitted_ns"]
        if start is None or end is None or end < start:
            return None
        context = SpanContext(int(trace.trace_id, 16), int(
            trace.parent_span_id if scope == "turn" else trace.span_id, 16
        ), False, TraceFlags(1))
        parent = None if scope == "turn" else SpanContext(
            int(trace.trace_id, 16), int(trace.parent_span_id, 16), False, TraceFlags(1)
        )
        attributes = {
            "benchmark.run_id": run_id, "benchmark.trial_id": trial_id,
            "benchmark.turn_id": row.id if isinstance(row, TurnResultRecord) else row.turn_id,
            "benchmark.attempt": request["attempts"], "benchmark.status": row.status,
            "benchmark.observation_version": "observation-v1",
            "sampling.reason": reason, "sampling.server_details_may_be_missing": not trace.sampled,
            "clock.uncertainty_ns": self.clock.uncertainty_ns,
        }
        if row.session_id is not None:
            attributes["benchmark.session_id"] = row.session_id
        for name in ("prompt_tokens", "completion_tokens"):
            value = row.usage.get(name)
            if _number(value):
                attributes["benchmark.usage." + name] = value
        # Only numeric metric values and contract descriptions cross this seam;
        # metadata, errors, body, endpoint and arbitrary usage fields do not.
        for name, metric in sorted(metrics.items()):
            if len(attributes) >= 240:
                attributes["benchmark.metrics_truncated"] = True
                break
            if self.formula_version is not None:
                attributes[f"benchmark.metric.{name}.formula_version"] = self.formula_version
            for field in ("unit", "availability", "unavailable_reason", "source", "formula_version"):
                value = metric.get(field)
                if isinstance(value, str):
                    attributes[f"benchmark.metric.{name}.{field}"] = value[:256]
            value = metric.get("statistics", {}).get("value")
            if _number(value):
                attributes[f"benchmark.metric.{name}.value"] = value
        events = [Event(name, timestamp=self.clock.unix(timestamp)) for name, timestamp in (
            ("request.start", request["started_ns"]), ("first_output", request["first_output_ns"]),
            ("last_output", request["last_output_ns"]), ("response.complete", request["response_completed_ns"]),
            ("result.ready", request.get("result_ready_ns")),
        ) if timestamp is not None and start <= timestamp <= end]
        return ReadableSpan(
            name="benchmark." + scope, context=context, parent=parent, resource=self.resource,
            attributes=attributes, events=events, kind=SpanKind.CLIENT if scope == "attempt" else SpanKind.INTERNAL,
            status=Status(StatusCode.ERROR if row.status == "failed" else StatusCode.UNSET),
            start_time=self.clock.unix(start), end_time=self.clock.unix(end),
        ), reason != "head"


class SpanQueue:
    def __init__(self, exporter, telemetry, capacity=2048, byte_limit=8 * 1024 * 1024, slow_rate=20):
        self.exporter, self.telemetry = exporter, telemetry
        self.capacity, self.byte_limit = capacity, byte_limit
        self.normal, self.priority = deque(), deque()
        self.count = self.bytes = 0
        self.incomplete = False
        self.closing = False
        self.slow_rate, self.tokens = slow_rate, max(1, slow_rate)
        self.refilled = monotonic()

    def offer(self, span, priority):
        if span.attributes.get("sampling.reason") == "slow":
            now = monotonic()
            self.tokens = min(max(1, self.slow_rate), self.tokens + (now - self.refilled) * self.slow_rate)
            self.refilled = now
            if self.tokens < 1:
                self.telemetry.sampled_out.labels("slow_budget").inc()
                return False
            self.tokens -= 1
        # Conservative field budget, not a Python RSS bound. Do not serialize JSON before protobuf.
        size = 1024 + sum(64 + 4 * (len(key) + len(str(value))) for key, value in span.attributes.items())
        size += sum(128 + 4 * len(event.name) for event in span.events)
        while self.count >= self.capacity or self.bytes + size > self.byte_limit:
            if not self.normal:
                self.incomplete = True
                self.telemetry.dropped.labels("overload").inc()
                return False
            _, victim_size = self.normal.popleft()
            self.incomplete = True
            self.count -= 1
            self.bytes -= victim_size
            self.telemetry.dropped.labels("evicted_normal").inc()
        (self.priority if priority else self.normal).append((span, size))
        self.count += 1
        self.bytes += size
        return True

    async def run(self):
        while not self.closing or self.normal or self.priority:
            if not self.normal and not self.priority:
                await asyncio.sleep(0.1)
                continue
            if not self.closing and len(self.normal) + len(self.priority) < 256:
                await asyncio.sleep(1)
            batch = []
            while len(batch) < 256 and (self.normal or self.priority):
                queue = self.normal if self.normal and (not self.priority or len(batch) % 4 == 3) else self.priority
                batch.append(queue.popleft())
            try:
                # The SDK owns short retry within its timeout; Alloy owns downstream retry.
                success = await asyncio.to_thread(self.exporter.export, tuple(item[0] for item in batch)) == SpanExportResult.SUCCESS
            except Exception:
                success = False
            if not success:
                self.telemetry.failures.inc()
                self.incomplete = True
                self.telemetry.dropped.labels("export_failed").inc(len(batch))
            self.count -= len(batch)
            self.bytes -= sum(item[1] for item in batch)


class ResultObserver:
    def __init__(self, telemetry, traces, settings):
        self.telemetry, self.traces = telemetry, traces
        self.builder = TraceBuilder(settings.slow_seconds)
        self.sequence = 0

    def consume(self, page):
        self.builder.formula_version = page.measurement_contract
        for change in page.changes:
            if change.sequence <= self.sequence:
                continue
            self.sequence = change.sequence
            row = change.record
            if isinstance(row, MeasurementRecord) and row.name == "observation":
                if not isinstance(row.value, Mapping):
                    raise TypeError("observation measurement must be a mapping")
                self.builder.clock = ClockAnchor(**row.value["clock"])
                self.telemetry.available.set(1)
            elif isinstance(row, (RunRecord, TrialResultRecord)):
                kind = "runs" if isinstance(row, RunRecord) else "trials"
                trial = change.trial_id or ""
                for status in ("pending", "preparing", "running", "succeeded", "failed", "cancelled"):
                    self.telemetry.status.labels(change.run_id, trial, kind, status).set(status == row.status)
                if isinstance(row, TrialResultRecord) and row.status in {"succeeded", "failed", "cancelled"}:
                    self.telemetry.retire.setdefault(trial, None)
            elif isinstance(row, (TurnResultRecord, AttemptResultRecord)):
                if change.trial_id is None:
                    raise ValueError("request result requires Trial identity")
                scope = "turn" if isinstance(row, TurnResultRecord) else "attempt"
                labels = (change.run_id, change.trial_id, scope, row.status)
                self.telemetry.groups.add(labels)
                self.telemetry.requests.labels(*labels).inc()
                trace = self.builder.build(row, change.run_id, change.trial_id)
                accepted = trace and self.traces.offer(*trace)
                context = trace[0].context if accepted else None
                exemplar = {"trace_id": context.trace_id.to_bytes(16).hex()} if context is not None else None
                for name, histogram in self.telemetry.histograms.items():
                    metric = row.metrics.get(name, {})
                    value = metric.get("statistics", {}).get("value")
                    unit = "s" if name in {"ttft", "e2e"} else "ms"
                    if metric.get("availability") == "available" and metric.get("unit") == unit and _number(value):
                        histogram.labels(*labels).observe(value if unit == "s" else value / 1000, exemplar=exemplar)
                    else:
                        self.telemetry.missing.labels(*labels, name).inc()
            elif isinstance(row, MetricPoint) and row.scope in {"run", "trial", "comparison"}:
                labels = (change.run_id, row.scope, row.scope_id, row.window, row.metric, row.statistic, row.unit)
                valid = row.availability == "available" and _number(row.value)
                self.telemetry.final_available.labels(*labels).set(valid)
                if valid:
                    self.telemetry.final.labels(*labels).set(row.value)
                else:
                    self.telemetry.final.remove(*labels)
