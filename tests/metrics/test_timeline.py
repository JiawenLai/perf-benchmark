from dataclasses import FrozenInstanceError, replace

import pytest

from perf_benchmark.pipeline.contracts.results import MetricSeries
from perf_benchmark.pipeline.results.measurement import OccupancyFact, SessionFact
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from perf_benchmark.plugins.metrics.standard.formulas import request_metrics, request_values
from tests.metrics.test_groups import fact


def test_flow_counts_keep_independent_half_open_event_cohorts():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        backend.consume((
            replace(fact("before"), offered_ns=9, admitted_ns=10, response_completed_ns=11),
            replace(fact("fail"), status="failed", offered_ns=10, admitted_ns=20, response_completed_ns=19),
            replace(fact("cancel"), status="cancelled", offered_ns=19, admitted_ns=11, response_completed_ns=20),
            replace(fact("end"), offered_ns=20, admitted_ns=9, response_completed_ns=None),
            replace(fact("unknown"), offered_ns=None, admitted_ns=None, response_completed_ns=None),
            replace(fact("other"), trial_id="other", offered_ns=11, admitted_ns=11, response_completed_ns=11),
        ))
        backend._flush_pending(force=True)
        assert backend._flow_counts("trial", 10, 20) == (2, 2, 2)
    finally:
        backend.close()


def test_late_long_turn_backfills_previously_published_interior_phase_buckets():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        second = 1_000_000_000
        backend.consume((OccupancyFact("trial", "in_flight", second, 1),
                         OccupancyFact("trial", "in_flight", 31 * second, 0)))
        published = {series.window.window: series for series in backend.timeline.emit(backend, force=True)}
        assert next(p for p in published["timeline:10000000000"].points
                    if p.metric == "output_concurrency").value is None
        backend.consume((replace(fact("long"), request_ns=second, first_ns=2 * second,
                                 last_ns=31 * second, response_completed_ns=31 * second),))
        updated = {series.window.window: series for series in backend.timeline.emit(backend, force=True)}
        for start in (10 * second, 20 * second):
            series = updated[f"timeline:{start}"]
            assert next(p for p in series.points if p.metric == "output_concurrency").value == 1
            assert next(p for p in series.points if p.metric == "pre_output_concurrency").value == 0
    finally:
        backend.close()


def test_live_publish_keeps_latest_long_turn_visible_during_history_backfill():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        second = 1_000_000_000
        backend.timeline._mark("trial", 0, 200 * second)
        backend.timeline.next_publish = 0
        turn = replace(
            fact("long"), offered_ns=100 * second, admitted_ns=100 * second,
            request_ns=100 * second, first_ns=101 * second, last_ns=275 * second,
            response_completed_ns=275 * second,
        )
        updates = backend.consume((turn, OccupancyFact("trial", "in_flight", 281 * second, 0)))
        live = {row.window.start_ns: row for row in updates if isinstance(row, MetricSeries)}
        assert set(live) == {0, 100 * second, 270 * second, 280 * second}
        assert next(point.value for point in live[100 * second].points
                    if point.metric == "ttft" and point.statistic == "p90") == 1
        assert next(point.value for point in live[270 * second].points
                    if point.metric == "completed_rps") == .1

        backfilled = [row.window.start_ns for row in backend.timeline.emit(backend, force=True)]
        assert backfilled == [stamp * second for stamp in range(10, 270, 10) if stamp != 100]
        assert backend.timeline.emit(backend, force=True) == ()
    finally:
        backend.close()


def test_final_publish_closes_the_last_occupancy_bucket_after_live_emission():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        second = 1_000_000_000
        backend.timeline.next_publish = 0
        updates = backend.consume((OccupancyFact("trial", "in_flight", second, 1),
                                   OccupancyFact("trial", "in_flight", 5 * second, 0)))
        live, = (row for row in updates if isinstance(row, MetricSeries))
        point = next(p for p in live.points if p.metric == "actual_in_flight_concurrency")
        assert point.unavailable_reason == "bucket_in_progress"

        final, = backend.timeline.emit(backend, force=True, final_trial="trial")
        assert final.window.window == live.window.window
        point = next(p for p in final.points if p.metric == "actual_in_flight_concurrency")
        assert point.availability == "available"
        assert point.value == pytest.approx(.4)
    finally:
        backend.close()


def test_session_rate_timeline_backfills_the_original_offer_bucket():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        sessions = tuple(
            SessionFact(str(i), "trial", i, "succeeded", None, None, None, {}, 1,
                        offered, offered, offered, offered, 30_000_000_000, 1)
            for i, offered in enumerate((1_000_000_000, 3_000_000_000))
        )
        backend.consume(sessions[:1])
        initial = backend.timeline.emit(backend, force=True)[0]
        point = next(p for p in initial.points if p.metric == "actual_session_rate")
        assert point.unavailable_reason == "insufficient_arrivals"
        backend.consume(sessions[1:])
        updated = backend.timeline.emit(backend, force=True)[0]
        assert updated.window.window == "timeline:0"
        point = next(p for p in updated.points if p.metric == "actual_session_rate")
        assert point.value == .5
        assert point.unit == "sessions/s"
    finally:
        backend.close()


def test_late_completion_replaces_start_bucket_and_itl_uses_individual_intervals():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        first = replace(fact('a'), request_ns=1_000_000_000, first_ns=2_000_000_000,
                        last_ns=2_110_000_000, response_completed_ns=3_000_000_000,
                        output_event_count=3,
                        response_samples=((2_000_000_000,1,1),(2_010_000_000,1,1),(2_110_000_000,1,1)))
        updates = backend.consume((first, OccupancyFact('trial','in_flight',1_000_000_000,1),
                                   OccupancyFact('trial','in_flight',3_000_000_000,0)))
        assert updates[0].metrics['itl'].statistics == {'am': 55}
        initial = backend.timeline.emit(backend, force=True)[0]
        def values(series, metric):
            return {p.statistic:p.value for p in series.points if p.metric==metric}
        assert values(initial, 'itl') == {'am':55, 'p50':10, 'p90':100, 'p95':100, 'p99':100, 'min':10, 'max':100}
        concurrency = next(p for p in initial.points if p.metric=='actual_in_flight_concurrency')
        assert concurrency.value is None and concurrency.unavailable_reason == 'bucket_in_progress'
        backend.consume((OccupancyFact('trial','in_flight',12_000_000_000,0),))
        closed = backend.timeline.emit(backend, force=True)[0]
        assert values(closed, 'actual_in_flight_concurrency')['value'] == pytest.approx(.2)
        with pytest.raises(FrozenInstanceError):
            initial.window.start_ns = 7
        late = replace(first, id='late', response_completed_ns=21_000_000_000,
                       first_ns=3_000_000_000, last_ns=3_050_000_000, output_event_count=2,
                       response_samples=((3_000_000_000,1,1),(3_050_000_000,1,1)))
        late_updates = backend.consume((late,))
        assert late_updates[0].metrics['itl'].statistics == {'am': 50}
        series = backend.timeline.emit(backend, force=True)
        assert [s.window.window for s in series] == ['timeline:0','timeline:10000000000','timeline:20000000000']
        updated = series[0]
        assert values(updated, 'itl')['am'] == pytest.approx(160/3)
        assert values(updated, 'itl')['p50'] == 50
        assert values(updated, 'e2e')['max'] == 20
        assert values(updated, 'e2e')['min'] == 2
        assert values(updated, 'workload_completion')['value'] == .4
        assert values(series[2], 'workload_completion')['value'] == .4
        assert all(p.value is None for p in series[2].points if p.metric=='e2e')
        assert backend.timeline.emit(backend, force=True) == ()
    finally:
        backend.close()


@pytest.mark.parametrize(('completion','events','mode','kind','reason'), [
    (None,3,'stream','text','usage_not_reported'),
    (1,1,'stream','text','insufficient_output_tokens'),
    (4,1,'stream','text','insufficient_output_events'),
    (2,3,'stream','text','output_events_exceed_tokens'),
    (4,3,'non_stream','text','non_streaming_response'),
    (4,3,'stream','non_text','non_text_output'),
])
def test_protocol_estimates_have_explicit_unavailability(completion, events, mode, kind, reason):
    item = replace(fact('a',completion=completion,mode=mode), output_event_count=events, output_kind=kind)
    metrics = request_metrics(item, request_values(item))
    for name in ('output_tokens_per_event_estimate','speculative_acceptance_proxy'):
        assert all(value is None for value in metrics[name].statistics.values())
        assert metrics[name].availability == 'unavailable'
        assert metrics[name].unavailable_reason == reason


def test_protocol_estimate_is_not_server_acceptance_and_has_distribution_counts():
    backend = StandardMetricsBackend({},seed=0)
    backend.open()
    try:
        backend.consume((replace(fact('a',completion=5),output_event_count=3),fact('missing',completion=None)))
        series = backend.timeline.emit(backend,force=True)[0]
        point = next(p for p in series.points if p.metric=='speculative_acceptance_proxy' and p.statistic=='am')
        assert point.value == .5
        assert point.source == 'estimated_protocol_events'
        assert (point.valid_sample_count,point.expected_sample_count,point.missing_sample_count)==(1,2,1)
    finally:
        backend.close()


def test_timeline_harmonic_throughput_uses_observed_samples_and_backfills_start_bucket():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        second = 1_000_000_000
        fast = replace(fact("fast", completion=101), request_ns=second,
                       first_ns=2 * second, last_ns=3 * second, response_completed_ns=3 * second)
        missing = replace(fast, id="missing", usage={})
        backend.consume((missing,))
        empty, = backend.timeline.emit(backend, force=True)
        unobserved = next(p for p in empty.points if (p.metric, p.statistic) == ("decode_throughput", "hm"))
        assert unobserved.value is None
        assert unobserved.unavailable_reason == "usage_not_reported"

        backend.consume((fast,))
        initial, = backend.timeline.emit(backend, force=True)
        first_hm = next(p for p in initial.points if (p.metric, p.statistic) == ("decode_throughput", "hm"))
        assert first_hm.value == 100
        slow = replace(fast, id="slow", last_ns=12 * second, response_completed_ns=12 * second)
        backend.consume((slow,))
        updated, completed_later = backend.timeline.emit(backend, force=True)
        assert updated.window == initial.window
        assert completed_later.window.start_ns == 10 * second
        decode = {p.statistic: p for p in updated.points if p.metric == "decode_throughput"}
        assert decode["am"].value == 55
        hm = decode["hm"]
        assert hm.value == pytest.approx(200 / 11)
        assert (hm.valid_sample_count, hm.expected_sample_count, hm.missing_sample_count) == (2, 3, 1)
        assert {p.metric for p in updated.points if p.statistic == "hm"} == {
            "prefill_throughput", "decode_throughput",
        }
    finally:
        backend.close()


def test_timeline_harmonic_prefill_preserves_non_positive_availability():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        backend.consume((fact("positive"), fact("zero", prompt=0)))
        series, = backend.timeline.emit(backend, force=True)
        hm = next(p for p in series.points if (p.metric, p.statistic) == ("prefill_throughput", "hm"))
        assert hm.value is None
        assert hm.unavailable_reason == "non_positive_samples"
        assert hm.valid_sample_count == 2
    finally:
        backend.close()


@pytest.mark.parametrize("mode,completion", [("stream", 4), ("non_stream", 4), ("stream", None)])
def test_selected_distribution_statistics_equal_full_calculation(mode, completion):
    from perf_benchmark.plugins.metrics.standard.timeline import STATISTICS

    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        backend.consume(tuple(replace(fact(str(i), mode=mode, completion=completion), first_ns=150 + i, last_ns=250 + i,
                                     response_samples=((150 + i, 1, 1), (250 + i, 1, 1)))
                              for i in range(25)))
        backend._flush_pending(force=True)
        full = backend._distribution_points('trial', 'test', 0, 1000, 25, 0, request_only=True)
        selected = backend._distribution_points('trial', 'test', 0, 1000, 25, 0,
                                                request_only=True, statistics=STATISTICS)
        expected = [p for p in full if p.statistic in STATISTICS]
        assert len(selected) == len(expected)
        for actual, reference in zip(selected, expected):
            assert replace(actual, value=reference.value) == reference
            if reference.value is None:
                assert actual.value is None
            else:
                assert actual.value == pytest.approx(reference.value, rel=1e-12, abs=1e-15)
    finally:
        backend.close()
