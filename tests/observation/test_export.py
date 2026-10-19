import asyncio
from dataclasses import asdict, fields
from threading import Event as ThreadEvent
from typing import Any

import pytest

pytest.importorskip("opentelemetry.sdk")
pytest.importorskip("prometheus_client")
from opentelemetry.sdk.trace.export import SpanExportResult
from prometheus_client import CollectorRegistry, start_http_server

from perf_benchmark.core.models import RequestMeasurements, TurnMeasurements, LifecycleMeasurements, freeze_snapshot
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.pipeline.contracts import ClockAnchor, ObservationSettings, TraceContext, ResultUpdate, ResultUpdateCursor, ResultUpdatePage
from perf_benchmark.pipeline.contracts.results import AttemptResultRecord, TurnResultRecord, ScalarMetricRecord
from perf_benchmark.integrations.observation_export import ResourceCollector, ResultObserver, SpanQueue, Telemetry, TraceBuilder


def record(*, status="succeeded", sampled=True, attempt=1, end=5_000_000_000) -> dict[str, Any]:
    trace = TraceContext.create("run", "turn", attempt, 1 if sampled else 0, seed=0, session_ordinal=0, turn_ordinal=0)
    request = RequestMeasurements(
        attempts=attempt, response_mode="stream", admitted_ns=900_000_000,
        started_ns=1_000_000_000, first_output_ns=2_000_000_000,
        last_output_ns=3_000_000_000, response_completed_ns=4_000_000_000,
        result_ready_ns=end, trace_context=trace,
        profile=RequestProfile(model="fixture-model"),
    )
    metric = {"unit": "s", "statistics": {"value": 3.0}, "availability": "available",
              "unavailable_reason": None, "source": "transport", "formula_version": "test-contract"}
    return {
        "turn_id": "turn", "session_id": "session", "trial_id": "trial", "attempt": attempt,
        "status": status, "measurements": asdict(request), "usage": {"prompt_tokens": 3, "completion_tokens": 2, "cached_tokens": 1},
        "metrics": {"e2e": metric, "ttft": {**metric, "statistics": {"value": 1.0}},
                    "tpot": {**metric, "unit": "ms", "statistics": {"value": 1000.0}}},
        "metadata": {"private": "SECRET"}, "error": "SECRET", "body": "SECRET",
    }


CLOCK = ClockAnchor(0, 1_000_000_000_000, 3)


def builder(slow=10):
    value = TraceBuilder(slow)
    value.clock = CLOCK
    return value


def public_record(scope, row):
    record_type = TurnResultRecord if scope == "turn" else AttemptResultRecord
    defaults = dict(id=row["turn_id"], ordinal=0, started_at=None, finished_at=None,
                    estimated_input_tokens=None, reference_output_tokens=None, requested_output_tokens=None,
                    error_origin=None, scenario_passed=None, trigger_ns=None, decision_ns=None, applied_ns=None, plan={})
    values = {**defaults, **row}
    frozen = dict(freeze_snapshot({field.name: values[field.name] for field in fields(record_type)}))
    from types import MappingProxyType
    frozen["metrics"] = MappingProxyType({name: ScalarMetricRecord(**metric) for name, metric in row["metrics"].items()})
    return record_type(**frozen)


def required_span(scope, row, run_id):
    result = builder().build(public_record(scope, row), run_id, "trial")
    assert result is not None
    return result


@pytest.mark.parametrize("status,sampled,slow,expected", [
    ("succeeded", False, 10, None), ("succeeded", True, 10, "head"),
    ("failed", False, 10, "error"), ("cancelled", False, 10, "error"),
    ("succeeded", False, 2, "slow"),
])
def test_sampling_and_client_summary_reason(status, sampled, slow, expected):
    result = builder(slow).build(public_record("attempt", record(status=status, sampled=sampled)), "run", "trial")
    if expected is None:
        assert result is None
    else:
        assert result is not None
        span, priority = result
        assert span.attributes is not None
        assert span.attributes["sampling.reason"] == expected
        assert span.attributes["sampling.server_details_may_be_missing"] is not sampled
        assert priority == (expected != "head")
        assert "SECRET" not in span.to_json()


def test_diagnostic_delay_does_not_change_metrics_or_raw_events():
    short = required_span("attempt", record(), "run")[0]
    delayed = required_span("attempt", record(end=9_000_000_000), "run")[0]
    assert delayed.attributes is not None
    assert delayed.end_time is not None and short.end_time is not None
    assert delayed.attributes["benchmark.metric.e2e.value"] == 3
    assert delayed.attributes["benchmark.metric.e2e.formula_version"] == "test-contract"
    assert delayed.end_time - short.end_time == 4_000_000_000
    assert [(e.name, e.timestamp) for e in delayed.events[:-1]] == [(e.name, e.timestamp) for e in short.events[:-1]]
    assert {e.name for e in delayed.events} == {"request.start", "first_output", "last_output", "response.complete", "result.ready"}


def test_gen_ai_attributes_only_map_reported_attempt_facts():
    span = required_span("attempt", record(), "run")[0]
    assert span.attributes["gen_ai.request.model"] == "fixture-model"
    assert span.attributes["gen_ai.usage.input_tokens"] == 3
    assert span.attributes["gen_ai.usage.output_tokens"] == 2
    assert span.attributes["gen_ai.usage.cache_read.input_tokens"] == 1
    assert "gen_ai.provider.name" not in span.attributes
    unknown = record()
    unknown["usage"] = {"prompt_tokens": None, "completion_tokens": True}
    unknown["measurements"]["profile"] = {}
    sparse = required_span("attempt", unknown, "run")[0]
    assert not any(key.startswith("gen_ai.") for key in sparse.attributes)


def test_unsent_admitted_failure_never_invents_request_start():
    row = record(status="failed", sampled=False)
    for field in ("started_ns", "first_output_ns", "last_output_ns", "response_completed_ns"):
        row["measurements"][field] = None
    span = required_span("attempt", row, "run")[0]
    assert [event.name for event in span.events] == ["result.ready"]
    assert span.start_time == CLOCK.unix(900_000_000)


def test_successful_retry_retains_parent_for_unsampled_error():
    row = record(sampled=False, attempt=2)
    request_values = dict(row["measurements"])
    request_values["trace_context"] = TraceContext(**request_values["trace_context"])
    request = RequestMeasurements(**request_values)
    row["measurements"] = asdict(TurnMeasurements(LifecycleMeasurements(0, 6_000_000_000), request, 500_000_000))
    span, priority = required_span("turn", row, "run")
    assert priority and span.parent is None
    assert span.start_time == CLOCK.unix(500_000_000)


async def test_incremental_consumer_deduplicates_and_rebuilds_without_recalculating():
    registry = CollectorRegistry()
    telemetry = Telemetry(registry)
    queue = SpanQueue(None, telemetry)
    observer = ResultObserver(telemetry, queue, ObservationSettings())
    row = record()
    # A different Metrics implementation owns this value; Observer must not derive 3s from timestamps.
    row["metrics"]["e2e"]["statistics"]["value"] = .123
    page = ResultUpdatePage((ResultUpdate(1, 0, 1, ('turn', 1), public_record('attempt', row), 'run', 'trial'),), ResultUpdateCursor('db', 1), 1, True, 'test-contract')
    await observer.consume(page)
    await observer.consume(page)
    labels = {"run": "run", "trial": "trial", "scope": "attempt", "status": "succeeded"}
    assert registry.get_sample_value("perf_benchmark_completed_total", labels) == 1
    assert registry.get_sample_value("perf_benchmark_e2e_seconds_sum", labels) == .123
    rebuilt = CollectorRegistry()
    other = ResultObserver(Telemetry(rebuilt), queue, ObservationSettings())
    await other.consume(page)
    assert rebuilt.get_sample_value("perf_benchmark_e2e_seconds_sum", labels) == .123


def test_span_queue_is_bounded_and_prefers_error_summaries():
    telemetry = Telemetry(CollectorRegistry())
    queue = SpanQueue(None, telemetry, capacity=2)
    normal = required_span("attempt", record(), "run")
    error = required_span("attempt", record(status="failed"), "run")
    queue.offer(*normal)
    queue.offer(*error)
    queue.offer(*error)
    assert queue.count == 2 and len(queue.priority) == 2 and not queue.normal
    queue.offer(*normal)
    assert queue.count == 2 and queue.incomplete
    tiny = SpanQueue(None, telemetry, byte_limit=1)
    tiny.offer(*error)
    assert tiny.count == tiny.bytes == 0 and tiny.incomplete


async def test_blocked_network_does_not_block_reading_or_defeat_inflight_bound():
    entered, release = ThreadEvent(), ThreadEvent()

    class Exporter:
        def export(self, spans):
            entered.set()
            release.wait(5)
            return SpanExportResult.SUCCESS

    telemetry = Telemetry(CollectorRegistry())
    queue = SpanQueue(Exporter(), telemetry, capacity=1)
    queue.offer(*required_span("attempt", record(), "run"))
    queue.close()
    task = asyncio.create_task(queue.run())
    try:
        async with asyncio.timeout(3):
            while not entered.is_set():
                await asyncio.sleep(.01)
        assert queue.count == 1 and not queue.normal and not queue.priority
        queue.offer(*required_span("attempt", record(status="failed"), "run"))
        assert queue.count == 1 and queue.incomplete
    finally:
        release.set()
        await task
    assert queue.count == queue.bytes == 0


def test_slow_budget_does_not_limit_head_samples_or_errors(monkeypatch):
    import perf_benchmark.integrations.observation_export as module

    now = [0.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    registry = CollectorRegistry()
    queue = SpanQueue(None, Telemetry(registry), slow_rate=.5)
    slow = builder(2).build(public_record("attempt", record(sampled=False)), "run", "trial")
    assert slow is not None
    assert queue.offer(*slow)
    assert not queue.offer(*slow)
    assert not queue.incomplete  # Deliberate sampling is distinct from losing an accepted export.
    assert registry.get_sample_value("perf_benchmark_trace_sampled_out_total", {"reason": "slow_budget"}) == 1
    now[0] = 2.0
    assert queue.offer(*slow)
    for row in (record(sampled=True), record(status="failed", sampled=False)):
        trace = builder(2).build(public_record("attempt", row), "run", "trial")
        assert trace is not None and queue.offer(*trace)


async def test_export_failure_does_not_add_another_retry_loop():
    class Exporter:
        calls = 0

        def export(self, spans):
            self.calls += 1
            return SpanExportResult.FAILURE

    exporter = Exporter()
    registry = CollectorRegistry()
    queue = SpanQueue(exporter, Telemetry(registry))
    queue.offer(*required_span("attempt", record(), "run"))
    queue.close()
    await queue.run()
    assert exporter.calls == 1
    assert queue.count == queue.bytes == 0 and queue.incomplete
    assert registry.get_sample_value("perf_benchmark_trace_export_failures_total") == 1


@pytest.mark.parametrize("pressure", ("count", "bytes"))
async def test_export_wakes_when_waiting_batch_fills(pressure):
    entered = ThreadEvent()

    class Exporter:
        def export(self, spans):
            entered.set()
            return SpanExportResult.SUCCESS

    queue = SpanQueue(Exporter(), Telemetry(CollectorRegistry()))
    span = required_span("attempt", record(), "run")
    queue.offer(*span)
    if pressure == "bytes":
        queue.byte_limit = queue.bytes * 5
    sender = asyncio.create_task(queue.run())
    try:
        await asyncio.sleep(0)  # Sender begins waiting for a partial batch.
        for _ in range(255 if pressure == "count" else 2):
            queue.offer(*span)
        assert await asyncio.to_thread(entered.wait, .5), "full batch slept instead of exporting"
        assert not queue.incomplete
    finally:
        queue.close()
        await sender
    assert queue.count == queue.bytes == 0


async def test_priority_batches_leave_capacity_for_normal_samples(monkeypatch):
    received = []

    class Exporter:
        def export(self, spans):
            received.extend(spans)
            return SpanExportResult.SUCCESS

    queue = SpanQueue(Exporter(), Telemetry(CollectorRegistry()))
    normal = required_span("attempt", record(), "run")
    error = required_span("attempt", record(status="failed"), "run")
    monkeypatch.setattr(normal[0], "to_json", lambda: pytest.fail("redundant JSON encoding"))
    for _ in range(300):
        queue.offer(*error)
    for _ in range(30):
        queue.offer(*normal)
    queue.close()
    await queue.run()
    assert len(received) == 330
    assert received[3].attributes["sampling.reason"] == "head"
    assert queue.count == queue.bytes == 0


async def test_timeline_buckets_do_not_create_prometheus_label_cardinality():
    from perf_benchmark.pipeline.contracts.results import MetricPoint
    registry = CollectorRegistry()
    observer = ResultObserver(Telemetry(registry), None, ObservationSettings())
    points = [MetricPoint('trial','trial',f'timeline:{i}', 'ttft','p99',.1,'s','test','available',None,'test') for i in range(100)]
    await observer.consume(ResultUpdatePage(tuple((ResultUpdate(i + 1, 0, i + 1, (p.window,), p, 'run', 'trial') for i, p in enumerate(points))), ResultUpdateCursor('db', 100), 100, True, 'test'))
    assert observer.position[0] == 100
    assert not [sample for metric in registry.collect() for sample in metric.samples if 'window' in sample.labels]


async def test_trace_page_allows_sender_to_run_before_page_is_consumed():
    telemetry = Telemetry(CollectorRegistry())
    queue = SpanQueue(None, telemetry)
    observer = ResultObserver(telemetry, queue, ObservationSettings(trace_mode="debug"))
    assert observer.builder is not None
    observer.builder.clock = CLOCK
    row = public_record("attempt", record())
    page = ResultUpdatePage(tuple((ResultUpdate(i, 0, i, ('turn', i), row, 'run', 'trial') for i in range(1, 501))), ResultUpdateCursor('db', 500), 500, True, 'test-contract')
    observed = []

    async def sender():
        await queue.wake.wait()
        observed.append(observer.position[0])

    task = asyncio.create_task(sender())
    try:
        await observer.consume(page)
        await task
        assert 0 < observed[0] < 500, "one synchronous page starved the export task"
    finally:
        task.cancel()


async def test_idle_export_waits_for_work_then_drains_on_close():
    exported = []

    class Exporter:
        def export(self, spans):
            exported.extend(spans)
            return SpanExportResult.SUCCESS

    queue = SpanQueue(Exporter(), Telemetry(CollectorRegistry()))
    sender = asyncio.create_task(queue.run())
    try:
        await asyncio.sleep(0)
        queue.offer(*required_span("attempt", record(), "run"))
        await asyncio.sleep(0)
        queue.close()
        await asyncio.wait_for(sender, .5)
        assert len(exported) == 1
        assert queue.count == queue.bytes == 0
    finally:
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)


async def test_empty_export_close_wakes_sender():
    queue = SpanQueue(None, Telemetry(CollectorRegistry()))
    sender = asyncio.create_task(queue.run())
    await asyncio.sleep(0)
    queue.close()
    await asyncio.wait_for(sender, .5)


async def test_first_span_after_idle_is_exported_by_batch_deadline():
    entered = ThreadEvent()

    class Exporter:
        def export(self, spans):
            entered.set()
            return SpanExportResult.SUCCESS

    queue = SpanQueue(Exporter(), Telemetry(CollectorRegistry()))
    sender = asyncio.create_task(queue.run())
    try:
        await asyncio.sleep(0)
        queue.offer(*required_span("attempt", record(), "run"))
        assert await asyncio.to_thread(entered.wait, 1.5)
    finally:
        queue.close()
        await asyncio.wait_for(sender, .5)


def resource_batch(at_ms, *, complete=True, value=50, membership="known"):
    return {"sample_started_at_ms": at_ms, "sample_finished_at_ms": at_ms + 10,
            "groups": {"benchmark": {"membership": membership, "expected_processes": 2,
                "metrics": {name: {"value": number if complete else None,
                                   "availability": "available" if complete else "unavailable",
                                   "reasons": [] if complete else ["process_exited"],
                                   "observed_processes": 2 if complete else 1}
                            for name, number in (("cpu_percent", value), ("rss_bytes", 2048))}}}}


def test_resource_registry_replaces_values_coverage_and_absent_groups():
    registry = CollectorRegistry()
    telemetry = Telemetry(registry)
    labels = {"process": "benchmark", "metric": "cpu_percent"}
    telemetry.resources.set_diagnostic_value("saver", "queued", 3)
    initial = resource_batch(1000)
    telemetry.resources.replace_process_samples(initial)
    initial["groups"]["benchmark"]["metrics"]["cpu_percent"]["value"] = 999
    assert registry.get_sample_value("perf_benchmark_resource", labels) == 50
    assert registry.get_sample_value("perf_benchmark_resource_sample_unixtime", labels) == 1
    assert registry.get_sample_value("perf_benchmark_resource_available", labels) == 1
    assert registry.get_sample_value("perf_benchmark_resource_expected_processes", {"process": "benchmark"}) == 2
    telemetry.resources.replace_process_samples(resource_batch(2000, complete=False))
    assert registry.get_sample_value("perf_benchmark_resource", labels) is None
    assert registry.get_sample_value("perf_benchmark_resource_available", labels) == 0
    assert registry.get_sample_value("perf_benchmark_resource_sample_unixtime", labels) == 2
    assert registry.get_sample_value("perf_benchmark_resource_observed_processes", labels) == 1
    telemetry.resources.replace_process_samples(resource_batch(3000, value=25))
    assert registry.get_sample_value("perf_benchmark_resource", labels) == 25
    assert registry.get_sample_value("perf_benchmark_resource_available", labels) == 1
    assert registry.get_sample_value("perf_benchmark_resource_sample_unixtime", labels) == 3
    telemetry.resources.replace_process_samples(resource_batch(4000, membership="not_applicable"))
    for name in ("resource", "resource_available", "resource_sample_unixtime", "resource_observed_processes"):
        assert registry.get_sample_value("perf_benchmark_" + name, labels) is None
    assert registry.get_sample_value("perf_benchmark_resource_expected_processes", {"process": "benchmark"}) is None
    assert registry.get_sample_value("perf_benchmark_resource", {"process": "saver", "metric": "queued"}) == 3


def test_resource_scrape_uses_one_generation_during_concurrent_publication():
    registry, collector = CollectorRegistry(), ResourceCollector()
    registry.register(collector)
    collector.replace_process_samples(resource_batch(1000, value=10))
    scrape = registry.collect()
    values = next(scrape)
    assert next(sample.value for sample in values.samples if sample.labels["metric"] == "cpu_percent") == 10
    collector.replace_process_samples(resource_batch(9000, value=90))
    old_metadata = {metric.name: metric for metric in scrape}
    assert all(sample.value == 1 for sample in old_metadata["perf_benchmark_resource_sample_unixtime"].samples)
    labels = {"process": "benchmark", "metric": "cpu_percent"}
    assert registry.get_sample_value("perf_benchmark_resource", labels) == 90
    assert registry.get_sample_value("perf_benchmark_resource_sample_unixtime", labels) == 9


def test_resource_collector_rejects_reversed_sampling_intervals():
    registry, collector = CollectorRegistry(), ResourceCollector()
    registry.register(collector)
    batch = resource_batch(2000)
    batch["sample_finished_at_ms"] = 1999
    collector.replace_process_samples(batch)
    labels = {"process": "benchmark", "metric": "cpu_percent"}
    assert registry.get_sample_value("perf_benchmark_resource", labels) is None
    assert registry.get_sample_value("perf_benchmark_resource_available", labels) == 0


def test_resource_metadata_does_not_accumulate_failure_reasons():
    registry, collector = CollectorRegistry(), ResourceCollector()
    registry.register(collector)
    counts = []
    for index in range(20):
        batch = resource_batch(index * 1000, complete=False)
        batch["groups"]["benchmark"]["metrics"]["cpu_percent"]["reasons"] = [f"detail-{index}"]
        collector.replace_process_samples(batch)
        samples = [sample for family in registry.collect() for sample in family.samples]
        assert all(set(sample.labels) <= {"process", "metric"} for sample in samples)
        counts.append(len(samples))
    assert min(counts) == max(counts) == 7


async def test_http_scraping_does_not_refresh_a_stalled_process_sample():
    from aiohttp import ClientSession
    from prometheus_client.parser import text_string_to_metric_families

    registry, collector = CollectorRegistry(), ResourceCollector()
    registry.register(collector)
    collector.replace_process_samples(resource_batch(1000, value=50))
    http, thread = start_http_server(0, addr="127.0.0.1", registry=registry)
    try:
        async with ClientSession() as client:
            for _ in range(2):
                async with client.get(f"http://127.0.0.1:{http.server_port}/metrics") as response:
                    assert response.status == 200
                    samples = {sample.name: sample.value for metric in text_string_to_metric_families(await response.text())
                               for sample in metric.samples if sample.labels.get("metric") == "cpu_percent"}
                assert samples["perf_benchmark_resource"] == 50
                assert samples["perf_benchmark_resource_sample_unixtime"] == 1
                assert samples["perf_benchmark_resource_available"] == 1
    finally:
        await asyncio.to_thread(http.shutdown)
        http.server_close()
        await asyncio.to_thread(thread.join, 1)
