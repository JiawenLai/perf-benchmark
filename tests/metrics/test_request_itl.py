"""Per-Turn ITL is a persisted summary of the existing raw event intervals."""

from dataclasses import replace

import pytest

from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from tests.metrics.test_groups import fact


@pytest.fixture
def backend():
    value = StandardMetricsBackend({}, seed=0)
    value.open()
    try:
        yield value
    finally:
        value.close()


@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled"])
def test_turn_itl_uses_observed_intervals_and_preserves_partial_outcomes(backend, status):
    item = replace(
        fact("observed", prompt=None, completion=None, status=status),
        response_samples=((100_000_000, 1, 1), (110_000_000, 1, 1), (150_000_000, 1, 1)),
        output_event_count=3,
    )
    update = backend.consume((item,))[0]
    metric = update.metrics["itl"]
    assert update.scope == "turn" and update.id == item.id
    assert metric.statistics == {"am": 25.0}
    assert metric.unit == "ms" and metric.source == "protocol_output_event"
    assert metric.availability == "available" and metric.unavailable_reason is None
    backend._flush_pending(force=True)
    assert backend.db.execute("SELECT value FROM itl ORDER BY value").fetchall() == [(10.0,), (40.0,)]


@pytest.mark.parametrize(("mode", "kind", "events", "samples", "reason"), [
    ("non_stream", "text", 2, ((10, 1, 1), (20, 1, 1)), "non_streaming_response"),
    (None, "text", 0, (), "response_mode_not_observed"),
    ("stream", "audio", 2, ((10, 0, 0), (20, 0, 0)), "non_text_output"),
    ("stream", "text", 0, (), "insufficient_output_events"),
    ("stream", "text", 1, ((10, 1, 1),), "insufficient_output_events"),
    ("stream", "text", 2, (), "no_samples"),
])
def test_turn_itl_reports_why_intervals_are_unavailable(backend, mode, kind, events, samples, reason):
    item = replace(fact("missing"), response_mode=mode, output_kind=kind,
                   output_event_count=events, response_samples=samples)
    metric = backend.consume((item,))[0].metrics["itl"]
    assert metric.statistics == {"am": None}
    assert metric.unit == "ms" and metric.source is None
    assert metric.availability == "unavailable" and metric.unavailable_reason == reason


def test_failed_turn_itl_does_not_enter_successful_timeline_distribution(backend):
    good = replace(fact("good", start=1_000_000), first_ns=2_000_000, last_ns=4_000_000,
                   response_completed_ns=5_000_000,
                   response_samples=((2_000_000, 1, 1), (4_000_000, 1, 1)))
    failed = replace(good, id="failed", status="failed", last_ns=102_000_000,
                     response_samples=((2_000_000, 1, 1), (102_000_000, 1, 1)))
    updates = backend.consume((good, failed))
    assert updates[0].metrics["itl"].statistics == {"am": 2.0}
    assert updates[1].metrics["itl"].statistics == {"am": 100.0}
    series = backend.timeline.emit(backend, force=True)[0]
    mean = next(point for point in series.points if point.metric == "itl" and point.statistic == "am")
    assert mean.value == 2.0
