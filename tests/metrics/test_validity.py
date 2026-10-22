from dataclasses import asdict, replace

import pytest

from perf_benchmark.pipeline.contracts import (
    ComparisonPoint, LoadProfile, RepetitionPlan, ResourceLimits, TrialFact,
    TrialSchedulingFact, ValidityRequirements, TrialOutcome, SloRule,
)
from perf_benchmark.pipeline.results.measurement import AttemptFact, SessionFact, OccupancyFact
from perf_benchmark.pipeline.scheduling.sweep import evaluate
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from perf_benchmark.plugins.metrics.standard.validity import assess
from perf_benchmark.plugins.metrics.standard.windows import MeasurementWindow
from tests.metrics.test_groups import fact as turn_fact


def measured_trial(backend, identity="trial", *, target=100, count=101, lag_ns=0, latency_ns=1_000_000,
                   requirements=None, status="succeeded", repetition=1, expected=1, closed=False, request_failure=False):
    origin, end = 1_000_000_000, 2_000_000_001
    for i in range(count):
        start = origin + i * 10_000_000
        turn = replace(turn_fact(f"{identity}-turn-{i}", start=start),
                       status="failed" if request_failure and i == 0 else "succeeded",
                       trial_id=identity, session_id=f"{identity}-session-{i}",
                       target_ns=start-lag_ns, offered_ns=start, admitted_ns=start,
                       request_ns=start, first_ns=start+latency_ns, last_ns=start+latency_ns,
                       response_completed_ns=start+latency_ns, turn_started_ns=start,
                       turn_completed_ns=start+latency_ns, response_samples=((1, start+latency_ns, 1),))
        assert turn.session_id is not None
        backend.consume((AttemptFact(**asdict(turn)), turn,
                         SessionFact(turn.session_id, identity, 0, turn.status, None, None, None, {}, 1,
                                     start, start, start, start, start+latency_ns, 1)))
    backend.consume((OccupancyFact(identity, "in_flight", origin, 1),
                     OccupancyFact(identity, "in_flight", end, 0)))
    scheduling = TrialSchedulingFact(offered_sessions=count, admitted_sessions=count, completed_sessions=count,
                                     offered_attempts=count, admitted_attempts=count, completed_attempts=count,
                                     offering_started_ns=origin, session_offering_finished_ns=end,
                                     request_offering_finished_ns=end)
    return backend.finalize_trial(TrialFact(
        identity, "failed" if request_failure else status, LoadProfile("test", target_concurrency=target if closed else None,
                                     target_request_rate=None if closed else target),
        ResourceLimits(1, 1, 1), ComparisonPoint("point", "max_concurrency" if closed else "request_rate", target),
        RepetitionPlan(repetition, expected), scheduling,
        requirements or ValidityRequirements(min_samples=50, min_duration_s=0.9, max_scheduler_lag_ms=5, load_tolerance_ratio=0.1), execution_status=status,
    ))


@pytest.fixture
def backend():
    result = StandardMetricsBackend({}, seed=7)
    result.open()
    try:
        yield result
    finally:
        result.close()


def test_pressure_excludes_response_drain_and_uses_offered_not_completion_rate(backend):
    report = measured_trial(backend, latency_ns=5_000_000_000)
    assert report.validity.status == "pass"
    observed = {key: value for key, value, unit in report.validity.observations}
    assert observed["request_offering_duration"] == pytest.approx(1)
    assert observed["request_load_ratio"] == pytest.approx(1)
    assert next(w for w in report.windows if w.window == "overall").duration_s > 5


@pytest.mark.parametrize("kwargs,reason", [
    ({"target": 200}, "request_pressure_outside_tolerance"),
    ({"target": 40}, "request_pressure_outside_tolerance"),
    ({"count": 10}, "insufficient_samples"),
    ({"lag_ns": 6_000_000}, "max_scheduler_lag_ms_violated"),
    ({"closed": True, "target": 2}, "concurrency_pressure_outside_tolerance"),
    ({"status": "failed"}, "execution_failed"),
    ({"requirements": ValidityRequirements()}, "load_tolerance_ratio_not_configured"),
    ({"requirements": ValidityRequirements(window="missing")}, "measurement_window_unavailable"),
])
def test_invalid_pressure_or_evidence_is_indeterminate(backend, kwargs, reason):
    validity = measured_trial(backend, **kwargs).validity
    assert validity.status == "indeterminate"
    assert reason in validity.reasons


def test_closed_loop_uses_actual_occupancy(backend):
    assert measured_trial(backend, closed=True, target=1).validity.status == "pass"


def test_scalar_slo_carries_real_request_denominator(backend):
    report = measured_trial(backend)
    point = next(p for p in report.points if p.window == "overall" and p.metric == "success_rate")
    assert point.valid_sample_count == point.expected_sample_count == 101
    assert point.missing_sample_count == 0


def test_valid_slo_failure_stays_in_repetitions_but_invalid_load_does_not(backend):
    for index, latency in enumerate((1_000_000, 50_000_000, 100_000_000), 1):
        assert measured_trial(backend, f"trial-{index}", latency_ns=latency,
                              repetition=index, expected=3).validity.status == "pass"
        backend.release_trial(f"trial-{index}")
    points = {(p.metric, p.statistic): p for p in backend.finalize_run("run") if p.window == "overall"}
    assert points["e2e", "p50_median"].value == pytest.approx(0.05)
    assert points["repetition_valid", "value"].value == 3
    assert points["repetition_qualified", "value"].value == 1
    # Recompute the same identity with insufficient evidence, as a failed finalization would do.
    measured_trial(backend, "trial-3", target=200, repetition=3, expected=3)
    points = {(p.metric, p.statistic): p for p in backend.finalize_run("run") if p.window == "overall"}
    assert points["repetition_valid", "value"].value == 2
    assert points["e2e", "p50_median"].value is None
    assert points["e2e", "p50_median"].valid_sample_count == 2


def test_single_repetition_does_not_claim_a_confidence_interval(backend):
    measured_trial(backend, expected=1)
    backend.release_trial('trial')
    points = {(p.metric, p.statistic): p for p in backend.finalize_run('run') if p.window == 'overall'}
    assert points == {}
    from perf_benchmark.plugins.metrics.standard.distributions import repetition_statistics
    assert repetition_statistics([1.0], 'single', seed=7)['bootstrap_median_ci_lower'] is None


def test_service_failures_do_not_turn_successful_tool_execution_into_missing_evidence(backend):
    report = measured_trial(backend, request_failure=True, expected=3)
    assert report.validity.status == 'pass'
    assert report.validity.execution_status == 'succeeded'
    success = next(p for p in report.points if p.metric == 'success_rate' and p.window == 'overall')
    assert success.value < 1 and success.valid_sample_count == 101


def measured_multiturn_trial(backend, *, identity="multiturn", session_target=50, request_target=100, tail_ns=0,
                             session_changes=None, requirements=None, repetition=1, expected=1):
    origin, end = 1_000_000_000, 2_000_000_001
    for index in range(50):
        session_id = f"{identity}-session-{index}"
        first = origin + index * 20_000_000
        for ordinal in range(2):
            start = first + ordinal * 10_000_000
            finished = start + 1_000_000 + (tail_ns if index == 49 and ordinal == 1 else 0)
            turn = replace(
                turn_fact(f"{identity}-turn-{index}-{ordinal}", start=start),
                trial_id=identity, session_id=session_id, ordinal=ordinal,
                target_ns=start, offered_ns=start, admitted_ns=start, request_ns=start,
                first_ns=start+1_000_000, last_ns=finished, response_completed_ns=finished,
                turn_started_ns=start, turn_completed_ns=finished,
                response_samples=((1, start+1_000_000, 1), (2, finished, 1)),
            )
            backend.consume((AttemptFact(**asdict(turn)), turn))
        session = SessionFact(
            session_id, identity, index, "succeeded", None, None, None, {}, 2,
            first, first, first, first, finished, 2,
        )
        backend.consume((replace(session, **(session_changes or {}).get(index, {})),))
    return backend.finalize_trial(TrialFact(
        identity, "succeeded", LoadProfile("session-open-loop", target_session_rate=session_target,
                                          target_request_rate=request_target),
        ResourceLimits(128, 128, 128), ComparisonPoint("point", "request_rate", request_target, "req/s"),
        RepetitionPlan(repetition, expected), TrialSchedulingFact(
            offered_sessions=50, admitted_sessions=50, completed_sessions=50,
            offered_attempts=100, admitted_attempts=100, completed_attempts=100,
            offering_started_ns=origin, session_offering_finished_ns=first+1,
            request_offering_finished_ns=end,
        ), requirements or ValidityRequirements(min_samples=50, min_duration_s=0.9, max_scheduler_lag_ms=5,
                                                load_tolerance_ratio=0.1), execution_status="succeeded",
    ))


@pytest.mark.parametrize("session_target,request_target,expected", [
    (50, 100, ()),
    (100, 100, ("session_pressure_outside_tolerance", "client_session_admission_pressure_outside_tolerance")),
    (50, 200, ("request_pressure_outside_tolerance", "client_request_admission_pressure_outside_tolerance")),
    (100, 200, ("request_pressure_outside_tolerance", "client_request_admission_pressure_outside_tolerance",
                "session_pressure_outside_tolerance", "client_session_admission_pressure_outside_tolerance")),
])
def test_multiturn_requires_both_session_and_request_pressure(backend, session_target, request_target, expected):
    report = measured_multiturn_trial(backend, session_target=session_target, request_target=request_target)
    assert report.validity.status == ("indeterminate" if expected else "pass")
    assert report.validity.reasons == expected
    observed = {key: value for key, value, unit in report.validity.observations}
    assert observed["session_load_ratio"] == pytest.approx(50/session_target, rel=0.03)
    assert observed["session_admitted_ratio"] == pytest.approx(50/session_target, rel=0.03)
    assert observed["request_load_ratio"] == pytest.approx(100/request_target, rel=0.03)
    assert observed["request_admitted_ratio"] == pytest.approx(100/request_target, rel=0.03)


def test_multiturn_pressure_keeps_separate_offering_ends_and_excludes_drain(backend):
    report = measured_multiturn_trial(backend, tail_ns=5_000_000_000)
    assert report.validity.status == "pass"
    observed = {key: value for key, value, unit in report.validity.observations}
    assert observed["request_offering_duration"] == pytest.approx(1)
    assert observed["session_load_ratio"] == pytest.approx(1)
    assert observed["request_load_ratio"] == pytest.approx(100/101)
    assert next(w for w in report.windows if w.window == "overall").duration_s > 5


def test_session_slo_cannot_borrow_turn_samples(backend):
    report = measured_multiturn_trial(backend)
    outcome = TrialOutcome("multiturn", "succeeded", TrialSchedulingFact(), report.points, report.validity)
    checks = evaluate(outcome, (
        SloRule("e2e", "p99", "le", "10s", 10, "s"),
        SloRule("session_duration", "p99", "le", "10s", 10000, "ms"),
        SloRule("session_success_rate", "value", "ge", 0.99, 0.99, "ratio"),
    ), "overall", 75)
    assert checks[0].status == "pass" and checks[0].valid_samples == 100
    assert all(check.status == "indeterminate" and check.reason == "insufficient_samples" for check in checks[1:])
    assert all(check.valid_samples == 50 for check in checks[1:])


@pytest.mark.parametrize("lag_ns,expected", [(0, "pass"), (5_000_000, "pass"), (5_000_001, "indeterminate")])
def test_session_lag_reuses_threshold_without_changing_request_metrics(backend, lag_ns, expected):
    baseline = measured_multiturn_trial(backend, identity="baseline")
    report = measured_multiturn_trial(backend, session_changes={10: {"target_ns": 1_200_000_000-lag_ns}})
    assert report.validity.status == expected
    assert report.validity.reasons == (() if expected == "pass" else ("session_scheduler_lag_ms_violated",))
    observed = {key: value for key, value, unit in report.validity.observations}
    assert observed["session_scheduler_lag_max"] == lag_ns / 1e6
    assert observed["scheduler_lag_max"] == 0
    assert observed["session_load_ratio"] == pytest.approx(1)
    assert tuple(replace(point, scope_id="same") for point in report.points) == tuple(
        replace(point, scope_id="same") for point in baseline.points
    )
    assert report.validity.execution_status == "succeeded"


def test_session_admission_wait_is_not_clock_lag(backend):
    report = measured_multiturn_trial(backend, session_changes={10: {"admitted_ns": 1_210_000_000}})
    assert report.validity.status == "pass"
    assert dict((key, value) for key, value, unit in report.validity.observations)["session_scheduler_lag_max"] == 0
    queue = next(p for p in report.points if p.window == "overall" and p.metric == "session_queue_delay")
    assert queue.value > 0


@pytest.mark.parametrize("changes", [{10: {"target_ns": None}}, {index: {"target_ns": None} for index in range(50)}])
def test_session_lag_requires_complete_timestamp_evidence(backend, changes):
    report = measured_multiturn_trial(backend, session_changes=changes)
    assert report.validity.reasons == ("session_scheduler_lag_unavailable",)
    assert report.validity.status == "indeterminate"
    assert ("session_scheduler_lag_max", None, "ms") in report.validity.observations


def test_session_clock_not_declared_is_not_checked(backend):
    report = measured_multiturn_trial(backend, session_target=None, session_changes={10: {"target_ns": None}})
    assert report.validity.status == "pass"
    assert not any(key == "session_scheduler_lag_max" for key, value, unit in report.validity.observations)


def test_session_lag_invalidates_repetition_qualification(backend):
    measured_multiturn_trial(backend, identity="baseline", expected=2)
    report = measured_multiturn_trial(backend, identity="delayed", expected=2, repetition=2,
                                     session_changes={10: {"target_ns": 1_100_000_000}})
    assert report.validity.reasons == ("session_scheduler_lag_ms_violated",)
    points = {(p.metric, p.statistic): p for p in backend.finalize_run("run") if p.window == "overall"}
    assert points["repetition_valid", "value"].value == 1
    assert points["repetition_qualified", "value"].value == 0


@pytest.mark.parametrize("index,window_end,session_end,expected_lag", [
    (5, 1_600_000_000, 1_800_000_000, 0),  # Offered before the selected window.
    (10, 1_600_000_000, 1_800_000_000, 100),  # Left edge included, target outside.
    (29, 1_600_000_000, 1_800_000_000, 100),
    (30, 1_600_000_000, 1_800_000_000, 0),  # Right edge excluded.
    (30, 2_000_000_000, 1_600_000_000, 0),  # Session offering end clips the window.
])
def test_session_lag_uses_its_offered_cohort(backend, index, window_end, session_end, expected_lag):
    measured_multiturn_trial(backend, tail_ns=5_000_000_000,
                             session_changes={index: {"target_ns": 900_000_000+index*20_000_000}})
    fact = TrialFact(
        "multiturn", "succeeded", LoadProfile("session-open-loop", target_session_rate=50, target_request_rate=100),
        ResourceLimits(128, 128, 128), None, RepetitionPlan(),
        TrialSchedulingFact(offered_sessions=50, admitted_sessions=50, completed_sessions=50,
                            offered_attempts=100, admitted_attempts=100, completed_attempts=100,
                            offering_started_ns=1_000_000_000, session_offering_finished_ns=session_end,
                            request_offering_finished_ns=2_000_000_000),
        ValidityRequirements(window="selected", min_samples=1, min_duration_s=0.1,
                             max_scheduler_lag_ms=5, load_tolerance_ratio=0.1), execution_status="succeeded",
    )
    validity = assess(backend, fact, (), (MeasurementWindow("selected", 1_200_000_000, window_end),))
    observed = {key: value for key, value, unit in validity.observations}
    assert observed["session_scheduler_lag_max"] == expected_lag
    assert observed["scheduler_lag_max"] == 0
    assert validity.status == ("indeterminate" if expected_lag else "pass")


@pytest.mark.parametrize("end", [None, 1_000_000_000])
def test_session_lag_missing_or_empty_interval_is_unavailable(backend, end):
    measured_multiturn_trial(backend)
    fact = TrialFact(
        "multiturn", "succeeded", LoadProfile("session-open-loop", target_session_rate=50, target_request_rate=100),
        ResourceLimits(128, 128, 128), None, RepetitionPlan(),
        TrialSchedulingFact(offered_sessions=50, admitted_sessions=50, completed_sessions=50,
                            offered_attempts=100, admitted_attempts=100, completed_attempts=100,
                            offering_started_ns=1_000_000_000, session_offering_finished_ns=end,
                            request_offering_finished_ns=2_000_000_000),
        ValidityRequirements(min_samples=1, min_duration_s=0.1, max_scheduler_lag_ms=5, load_tolerance_ratio=0.1),
        execution_status="succeeded",
    )
    validity = assess(backend, fact, (), (MeasurementWindow("overall", 1_000_000_000, 2_000_000_000),))
    assert validity.status == "indeterminate" and "session_scheduler_lag_unavailable" in validity.reasons
    assert ("session_scheduler_lag_max", None, "ms") in validity.observations
