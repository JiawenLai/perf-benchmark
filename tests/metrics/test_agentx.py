"""Pinned AgentX arithmetic, profiling membership, and reliable result delivery."""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from perf_benchmark.core.models import (
    LifecycleMeasurements, RequestMeasurements, Run, Session, Trial, Turn, TurnMeasurements,
)
from perf_benchmark.pipeline.contracts import AgentXReplayFact
from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.results import MetricPoint, TrialFactRecord
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.metrics.standard.agentx import FORMULA_VERSION, WINDOW, profiling_report
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path
from tests.metrics.test_groups import fact


NS = 1_000_000_000


def _replay(**changes):
    return replace(AgentXReplayFact(NS, 15 * NS, False, "unverified", 10.0), **changes)


def _trial(replay=None, **changes):
    return replace(TrialFact(
        "trial", "succeeded", LoadProfile("agentx-replay"), ResourceLimits(1, 1, 1),
        None, RepetitionPlan(), TrialSchedulingFact(agentx=replay or _replay()),
    ), **changes)


def _turn(identifier, *, start=NS, first=2 * NS, last=3 * NS, end=4 * NS, **changes):
    return replace(fact(identifier, start=start), first_ns=first, last_ns=last,
                   response_completed_ns=end, turn_completed_ns=end, **changes)


@pytest.fixture
def backend():
    value = StandardMetricsBackend({}, seed=0)
    value.open()
    try:
        yield value
    finally:
        value.close()


def _report(backend, turns, replay=None, **changes):
    backend.consume(turns)
    backend._flush_pending(force=True)
    points, windows, diagnostics = profiling_report(backend.db, _trial(replay, **changes))
    return {(p.metric, p.statistic): p for p in points}, windows, diagnostics["agentx"]


@pytest.mark.parametrize("changes", [
    {"profiling_started_ns": True}, {"profiling_started_ns": -1},
    {"profiling_finished_ns": 1.5}, {"profiling_finished_ns": NS},
    {"profiling_finished_ns": NS - 1}, {"warmup_completed": 1},
    {"cache_isolation": "unknown"}, {"cache_isolation": []},
    {"profiling_duration_s": True}, {"profiling_duration_s": 0},
    {"profiling_duration_s": float("nan")}, {"profiling_duration_s": float("inf")},
    {"reference_version": "latest"},
])
def test_replay_fact_rejects_untyped_or_ambiguous_measurement_inputs(changes):
    with pytest.raises((ValueError, TypeError)):
        _replay(**changes)


def test_scheduling_requires_typed_agentx_facts():
    with pytest.raises(TypeError, match="AgentXReplayFact"):
        TrialSchedulingFact(agentx={"profiling_started_ns": NS})


@pytest.mark.parametrize("phase", [None, "formal", "", True])
def test_measurement_phase_rejects_unknown_values(phase):
    with pytest.raises(ValueError, match="phase"):
        RequestMeasurements(phase=phase)
    with pytest.raises(ValueError, match="phase"):
        replace(_turn("bad-phase"), phase=phase)


def test_profiling_credit_phase_excludes_warmup_even_after_the_barrier(backend):
    profile = _turn("profile")
    # A warmup credit can complete after the profile barrier. Its timestamp,
    # usage and failure must not redefine profiling membership or coverage.
    warmup = _turn("warmup", start=10 * NS, first=11 * NS, last=12 * NS,
                   end=14 * NS, phase="warmup", usage={"completion_tokens": 1000})
    failed_warmup = replace(warmup, id="failed-warmup", status="failed")
    points, _, diagnostics = _report(backend, (profile, warmup, failed_warmup))
    assert points[("agentx_request_itl", "n")].value == 1
    assert points[("agentx_output_token_throughput", "value")].value == pytest.approx(4 / 14)
    assert points[("agentx_ttft_duration_coverage", "value")].value == 0.1
    assert points[("agentx_itl_duration_coverage", "value")].value == 0.3
    assert diagnostics["succeeded"] == 1 and diagnostics["failed"] == 0
    ordinary = backend.finalize_trial(_trial())
    total = next(p for p in ordinary.points if p.window == "overall"
                 and p.metric == "total_completion_tokens" and p.statistic == "value")
    assert total.value == 1004  # Existing ordinary-metric cohorts are unchanged.


def test_agentx_formulas_match_reference_arithmetic_and_include_drain(backend):
    # Profiling membership is authoritative at Trial scope: the first start is
    # before the declared clock boundary; the second request completes in drain.
    first = _turn("first", start=900_000_000, first=1_200_000_000,
                  last=1_500_000_000, end=1_800_000_000,
                  usage={"completion_tokens": 5})
    drain = _turn("drain", start=10_900_000_000, first=11 * NS,
                  last=12 * NS, end=14 * NS, usage={"completion_tokens": 5})
    failed = _turn("failed", last=100 * NS, end=101 * NS,
                   status="failed", usage={"completion_tokens": 10_000})
    cancelled = replace(failed, id="cancelled", status="cancelled")
    points, windows, diagnostics = _report(backend, (first, drain, failed, cancelled))

    # Hand transcription of reference RequestLatencyMetric + ITL. Last content
    # is the endpoint; the usage/DONE tail cannot change ordinary AgentX ITL.
    expected_itls = [
        ((t.last_ns-t.request_ns)-(t.first_ns-t.request_ns)) / (t.usage["completion_tokens"]-1) / 1e6
        for t in (first, drain)
    ]
    assert expected_itls == [75.0, 250.0]
    assert points[("agentx_request_itl", "am")].value == sum(expected_itls) / 2
    assert points[("agentx_request_itl", "n")].value == 2
    assert points[("agentx_request_itl", "eligible_n")].value == 2
    assert [points[("agentx_request_itl", stat)].unit for stat in ("am", "n", "eligible_n")] == [
        "ms", "samples", "samples",
    ]
    throughput = points[("agentx_output_token_throughput", "value")]
    assert throughput.value == pytest.approx(10 / 14)
    assert throughput.unit == "tok/s" and throughput.formula_version == FORMULA_VERSION
    assert points[("agentx_ttft_duration_coverage", "value")].value == 1.0
    assert points[("agentx_itl_duration_coverage", "value")].value == 1.0
    assert windows[0].window == WINDOW and windows[0].duration_s == 14.0
    assert diagnostics["failed"] == 1 and diagnostics["cancelled"] == 1
    assert diagnostics["cohort"] == "profiling_credit_requests_including_drain"
    assert diagnostics["submission_valid"] is False
    assert "warmup_not_completed" in diagnostics["submission_invalid_reasons"]
    assert "cache_isolation_not_verified" in diagnostics["submission_unknown_reasons"]


def test_zero_content_span_is_not_confused_with_unavailable_standard_tpot(backend):
    item = _turn("batched", first=2 * NS, last=2 * NS, end=4 * NS,
                 output_event_count=1, usage={"completion_tokens": 4})
    update = backend.consume((item,))[0]
    assert update.metrics["tpot"].availability == "unavailable"
    backend._flush_pending(force=True)
    points, _, _ = profiling_report(backend.db, _trial())
    mean = next(p for p in points if p.metric == "agentx_request_itl" and p.statistic == "am")
    assert mean.value == 0.0 and mean.availability == "available"


def test_missing_usage_preserves_unknown_total_without_discarding_known_latency(backend):
    points, _, diagnostics = _report(backend, (
        _turn("known"), _turn("unknown", usage={}),
    ))
    throughput = points[("agentx_output_token_throughput", "value")]
    assert throughput.value is None and throughput.availability == "unavailable"
    assert throughput.unavailable_reason == "incomplete_completion_usage"
    assert (throughput.valid_sample_count, throughput.expected_sample_count, throughput.missing_sample_count) == (1, 2, 1)
    assert points[("agentx_request_itl", "n")].value == 1
    assert points[("agentx_request_itl", "eligible_n")].value == 2
    assert diagnostics["completion_usage_observed"] == 1


@pytest.mark.parametrize("changes", [
    {"response_mode": "non_stream"}, {"output_kind": "audio"},
    {"usage": {"completion_tokens": 1}}, {"first_ns": None}, {"last_ns": None},
    {"last_ns": NS},
])
def test_unobservable_itl_is_not_filled_with_zero(backend, changes):
    points, _, _ = _report(backend, (replace(_turn("unobservable"), **changes),))
    assert points[("agentx_request_itl", "am")].value is None
    assert points[("agentx_request_itl", "am")].unavailable_reason == "no_eligible_samples"


@pytest.mark.parametrize(("elapsed", "passed"), [(9.5, True), (9.499, False)])
def test_coverage_uses_planned_duration_and_inclusive_95_percent_boundary(backend, elapsed, passed):
    stamp = NS + int(elapsed * NS)
    item = _turn("coverage", first=stamp, last=stamp, end=stamp,
                 usage={"completion_tokens": 2})
    # Actual observation duration is longer than planned. Using it as the
    # coverage denominator would wrongly reject the exact 95% boundary.
    replay = _replay(warmup_completed=True, cache_isolation="verified")
    points, _, diagnostics = _report(backend, (item,), replay)
    assert points[("agentx_ttft_duration_coverage", "value")].value == pytest.approx(elapsed / 10)
    assert points[("agentx_itl_duration_coverage", "value")].value == pytest.approx(elapsed / 10)
    assert diagnostics["latency_coverage"]["passed"] is passed
    assert diagnostics["submission_valid"] is (None if passed else False)
    assert "context_overflow_not_classified" in diagnostics["submission_unknown_reasons"]


def test_no_signal_has_reference_zero_coverage_but_no_invented_throughput(backend):
    points, _, diagnostics = _report(backend, ())
    assert points[("agentx_ttft_duration_coverage", "value")].value == 0
    assert points[("agentx_itl_duration_coverage", "value")].value == 0
    assert points[("agentx_output_token_throughput", "value")].value is None
    assert points[("agentx_request_itl", "am")].value is None
    assert diagnostics["latency_coverage"]["passed"] is False


def test_default_metrics_are_unchanged_and_typed_fact_is_required(backend):
    plain = replace(_trial(), load_profile=LoadProfile("test"), scheduling=TrialSchedulingFact())
    assert profiling_report(backend.db, plain) == ((), (), {})
    with pytest.raises(ValueError, match="agentx-replay"):
        profiling_report(backend.db, replace(_trial(), load_profile=LoadProfile("test")))


async def test_agentx_metrics_checks_and_typed_facts_round_trip_through_result_reader(tmp_path, stage_context):
    run = Run(id="agentx-run", name="AgentX derived results")
    trial = Trial(id="trial", run_id=run.id, status="succeeded")
    session = Session(id="session", trial_id=trial.id, turns=[])
    turn = Turn(
        id="turn", session_id=session.id, request_payload_ref=PayloadRef(0, 1),
        status="succeeded", usage={"completion_tokens": 4},
        measurements=TurnMeasurements(
            lifecycle=LifecycleMeasurements(started_ns=NS),
            request=RequestMeasurements(
                attempts=1, response_mode="stream", started_ns=NS,
                first_output_ns=2 * NS, last_output_ns=3 * NS,
                response_completed_ns=4 * NS, output_event_count=2,
            ),
        ),
    )
    warmup = replace(
        turn, id="warmup", ordinal=1, usage={"completion_tokens": 1000},
        measurements=replace(turn.measurements, request=replace(turn.measurements.request, phase="warmup")),
    )
    database = tmp_path / "agentx.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(database)}), run, stage_context("saver", run=run))
    runtime = await MetricsRuntime.create(
        StandardMetrics({}), stage_context("metrics", run=run),
        publish_results=sink.write_results, wait_for_results=sink.wait_for_headroom,
    )
    try:
        await sink.write_trial(trial)
        await sink.write_session(session)
        collector = await runtime.open_trial(trial)
        collector.record_attempt(warmup, AttemptResult(
            warmup.id, 1, request=warmup.measurements.request, usage=warmup.usage,
        ))
        collector.record_turn(warmup)
        collector.record_turn(turn)
        report = await collector.finalize(trial, _trial())
        await collector.close()
        await sink.write_metric_points(report.points)
        await sink.write_trial(trial, _trial())
        await sink.flush()
        reader = await asyncio.to_thread(SQLiteResultReader, database)
        metrics = await asyncio.to_thread(reader.metric_points, run.id, scope="trial", scope_id=trial.id, window=WINDOW)
        assert metrics["agentx_request_itl"]["statistics"]["am"] == pytest.approx(1000 / 3)
        assert metrics["agentx_request_itl"]["formula_version"] == FORMULA_VERSION
        assert {key: meta["unit"] for key, meta in metrics["agentx_request_itl"]["statistic_metadata"].items()} == {
            "am": "ms", "n": "samples", "eligible_n": "samples",
        }
        assert metrics["agentx_output_token_throughput"]["statistics"]["value"] == pytest.approx(4 / 14)
        stored = await asyncio.to_thread(reader.measurements, run.id, scope="trial", scope_id=trial.id)
        assert stored["diagnostics"]["agentx"]["submission_valid"] is False
        updates = await asyncio.to_thread(reader.read_updates, limit=5000)
        restored = next(u.record.fact for u in updates.updates if isinstance(u.record, TrialFactRecord))
        assert restored.scheduling.agentx == _replay()
        assert isinstance(restored.scheduling.agentx, AgentXReplayFact)
        turns = await asyncio.to_thread(lambda: {r["turn_id"]: r for r in reader.iter_turn_records(run.id)})
        attempts = await asyncio.to_thread(lambda: list(reader.iter_attempt_records(run.id)))
        assert turns["warmup"]["measurements"]["request"]["phase"] == "warmup"
        assert turns["turn"]["measurements"]["request"]["phase"] == "profiling"
        assert attempts[0]["measurements"]["phase"] == "warmup"
        run.status = "succeeded"
        run.finished_at = datetime.now(timezone.utc).isoformat()
        await sink.finalize(run)
    finally:
        await runtime.close()
        await sink.close()

    def archived_itl():
        reader = SQLiteSaver.open_reader(str(archive_path(database)))
        return {p.statistic: (p.value, p.unit) for p in reader.iter_summary_records(run.id)
                if isinstance(p, MetricPoint) and p.metric == "agentx_request_itl"}

    assert await asyncio.to_thread(archived_itl) == {
        "am": (pytest.approx(1000 / 3), "ms"), "n": (1, "samples"), "eligible_n": (1, "samples"),
    }
