"""SGLang #43967 goodput.py semantics. Published TTFT/ITL/TPOT/E2E formulas stay put."""

import asyncio

import pytest

from perf_benchmark.app.main import apply_goodput_flag, parser
from perf_benchmark.core.models import (
    LifecycleMeasurements,
    RequestMeasurements,
    Run,
    Trial,
    Turn,
    TurnMeasurements,
)
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile,
    RepetitionPlan,
    ResourceLimits,
    TrialFact,
    TrialSchedulingFact,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics, parse_settings
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION
from perf_benchmark.plugins.metrics.standard.goodput import (
    RequestOutput,
    calculate_goodput,
    parse_goodput_pair,
    serving_goodput_points,
)


SLOS = {"ttft": 2000.0, "tpot": 50.0, "e2el": 20000.0}


def _reference_goodput(outputs, slos, dur_s):
    """Hand transcription of SGLang calculate_goodput at 3671503e44."""
    num_good = 0
    num_met = dict.fromkeys(slos, 0)
    for output in outputs:
        if not output.success:
            continue
        tpot = 0.0
        if output.output_len > 1:
            tpot = (output.latency - output.ttft) / (output.output_len - 1)
        observed_ms = {
            "ttft": output.ttft * 1000,
            "tpot": tpot * 1000,
            "e2el": output.latency * 1000,
        }
        met = [name for name, slo in slos.items() if observed_ms[name] <= slo]
        for name in met:
            num_met[name] += 1
        if len(met) == len(slos):
            num_good += 1
    sent = len(outputs)
    return (
        num_good / dur_s,
        num_good / sent,
        {name: count / sent for name, count in num_met.items()},
    )


def test_calculate_goodput_matches_goodput_py_hand_calculation():
    # output_len <= 1 observes TPOT 0 even though latency - ttft is 4.9s.
    # The failed row would meet every SLO and must stay out of the numerator.
    # success=True is the recorded flag: SGLang #40881 still counts an
    # abort-inside-200 as good when that flag is success and the SLOs hold.
    outputs = [
        RequestOutput(success=True, ttft=0.1, latency=5.0, output_len=1),
        RequestOutput(success=True, ttft=0.1, latency=0.5, output_len=5),
        RequestOutput(success=False, ttft=0.01, latency=0.02, output_len=8),
        RequestOutput(success=True, ttft=0.05, latency=0.2, output_len=0),
    ]
    result = calculate_goodput(outputs, SLOS, 10.0)
    reference = _reference_goodput(outputs, SLOS, 10.0)

    # This fixture has a failure and no cancellation or missing measurement, so the
    # GuideLLM determined population matches the SGLang sent denominator.
    assert result.request_goodput == pytest.approx(reference[0]) == pytest.approx(0.2)
    assert result.slo_attainment == pytest.approx(reference[1]) == pytest.approx(0.5)
    assert result.slo_attainment_by_metric == pytest.approx(reference[2])
    assert result.slo_attainment_by_metric["ttft"] == pytest.approx(0.75)
    assert result.slo_attainment_by_metric["tpot"] == pytest.approx(0.5)
    assert result.slo_attainment_by_metric["e2el"] == pytest.approx(0.75)
    assert result.score.combined.conforming == 2
    assert result.score.combined.determined == 4
    assert result.output_token_goodput == pytest.approx(0.1)
    assert result.goodput_slos_ms == SLOS


def test_goodput_pair_accepts_only_ttft_tpot_e2el_milliseconds():
    assert parse_goodput_pair("ttft:2000") == ("ttft", 2000.0)
    assert parse_goodput_pair("tpot:100") == ("tpot", 100.0)
    assert parse_goodput_pair("e2el:20000") == ("e2el", 20000.0)
    for pair in ("e2e:1", "itl:1", "ttft", "ttft:", "ttft:0", "ttft:-1", "ttft:nan", "ttft:1ms"):
        with pytest.raises(ValueError):
            parse_goodput_pair(pair)


def test_goodput_slos_setting_rejects_unknown_keys():
    with pytest.raises(ValueError, match="unsupported goodput SLO"):
        parse_settings({"goodput_slos": {"e2e": 1}})
    parsed = parse_settings({"goodput_slos": {"e2el": 20000, "ttft": 2000}})
    assert parsed["goodput_slos"] == {"e2el": 20000.0, "ttft": 2000.0}


def test_cli_goodput_flag_is_optional_and_strict():
    assert parser().parse_args(["run", "config.yaml"]).goodput is None
    args = parser().parse_args(["run", "config.yaml", "--goodput", "ttft:2000", "tpot:100", "e2el:20000"])
    assert args.goodput == {"ttft": 2000.0, "tpot": 100.0, "e2el": 20000.0}
    for argv in (
        ["run", "config.yaml", "--goodput", "itl:1"],
        ["run", "config.yaml", "--goodput", "e2e:10"],
        ["run", "config.yaml", "--goodput", "ttft:0"],
        ["run", "config.yaml", "--goodput", "ttft:1", "ttft:2"],
    ):
        with pytest.raises(SystemExit):
            parser().parse_args(argv)


def test_absent_goodput_flag_does_not_change_metrics_settings():
    config = {"pipeline": {"metrics": {"plugin": "standard", "settings": {"goodput": {"rules": []}}}}}
    apply_goodput_flag(config, None)
    assert "goodput_slos" not in config["pipeline"]["metrics"]["settings"]
    apply_goodput_flag(config, {"ttft": 2000.0})
    assert config["pipeline"]["metrics"]["settings"]["goodput_slos"] == {"ttft": 2000.0}
    assert config["pipeline"]["metrics"]["settings"]["goodput"] == {"rules": []}
    with pytest.raises(ValueError, match="already set"):
        apply_goodput_flag(config, {"tpot": 10.0})


def _fact(trial):
    return TrialFact(
        trial.id,
        trial.status,
        LoadProfile("test", target_concurrency=1, max_active_sessions=1, max_concurrency=1),
        ResourceLimits(1, 1, 1),
        None,
        RepetitionPlan(),
        TrialSchedulingFact(),
    )


def _turn(identifier, status, started, completed, *, first=None, last=None, events=0, completion=None, mode="stream"):
    return Turn(
        id=identifier,
        request_payload_ref=PayloadRef(0, 1),
        status=status,
        usage={"prompt_tokens": 4, "completion_tokens": completion} if completion is not None else {},
        measurements=TurnMeasurements(
            lifecycle=LifecycleMeasurements(started_ns=started, completed_ns=completed),
            request=RequestMeasurements(
                attempts=1,
                response_mode=mode,
                target_ns=started,
                offered_ns=started,
                admitted_ns=started,
                started_ns=started,
                first_output_ns=first,
                last_output_ns=last,
                response_completed_ns=completed,
                output_event_count=events,
            ),
        ),
    )


async def _overall(stage_context, settings, turns):
    run = Run(name="goodput")
    ctx = stage_context("metrics", settings, run)
    trial = Trial(id="trial", status="succeeded")
    batches = []

    def publish(batch):
        if batch.turns:
            batches.append(batch.turns)

    runtime = await MetricsRuntime.create(
        StandardMetrics(settings),
        ctx,
        publish_results=publish,
        wait_for_results=lambda: asyncio.sleep(0),
    )
    collector = await runtime.open_trial(trial)
    for turn in turns:
        collector.record_turn(turn)
    points = (await collector.finalize(trial, _fact(trial))).points
    await collector.close()
    await runtime.finalize(run)
    await runtime.close()
    overall = {(point.metric, point.statistic): point for point in points if point.window == "overall"}
    return overall, {turn.id: turn for batch in batches for turn in batch}


def _sample_turns():
    # Single output token: published TPOT stays unavailable. Goodput TPOT is 0,
    # so a 4.9s latency-ttft gap still meets tpot <= 75ms.
    single = _turn(
        "single", "succeeded", 1_000_000_000, 6_000_000_000,
        first=1_100_000_000, last=1_100_000_000, events=1, completion=1,
    )
    # Text span is 200ms / 4 = 50ms published TPOT. Goodput uses
    # (e2e - ttft) / 4 = 100ms and misses tpot <= 75ms.
    drained = _turn(
        "drained", "succeeded", 2_000_000_000, 2_500_000_000,
        first=2_100_000_000, last=2_300_000_000, events=2, completion=5,
    )
    failed = _turn(
        "failed", "failed", 3_000_000_000, 3_050_000_000,
        first=3_010_000_000, last=3_020_000_000, events=2, completion=4,
    )
    cancelled = _turn(
        "cancelled", "cancelled", 4_000_000_000, 4_050_000_000,
        first=4_010_000_000, last=4_020_000_000, events=2, completion=4,
    )
    return (single, drained, failed, cancelled)


def _assert_population(overall, metric, conforming, determined):
    attainment = overall[(f"slo_attainment_{metric}" if metric else "slo_attainment", "value")]
    prefix = f"_{metric}" if metric else ""
    assert attainment.formula_version == "serving-goodput-v2"
    assert overall[(f"slo_conforming{prefix}", "value")].value == conforming
    assert overall[(f"slo_determined{prefix}", "value")].value == determined
    assert overall[(f"slo_conforming{prefix}", "value")].unit == "requests"
    if determined == 0:
        assert attainment.availability == "unavailable"
        assert attainment.unavailable_reason == "no_determined_requests"
        assert attainment.value is None
        return
    assert attainment.availability == "available"
    assert attainment.value == pytest.approx(conforming / determined)
    assert attainment.expected_sample_count == determined
    assert attainment.valid_sample_count == conforming


async def test_serving_goodput_excludes_cancelled_and_does_not_rewrite_tpot(stage_context):
    settings = parse_settings({"goodput_slos": {"ttft": 2000, "tpot": 75, "e2el": 20000}})
    overall, turns = await _overall(stage_context, settings, _sample_turns())
    duration = overall[("window_duration", "value")].value

    single_tpot = turns["single"].metrics["tpot"]
    assert single_tpot.availability == "unavailable"
    assert all(value is None for value in single_tpot.statistics.values())
    assert turns["drained"].metrics["tpot"].statistics["value"] == pytest.approx(50.0)
    assert overall[("tpot", "p50")].formula_version == FORMULA_VERSION
    assert overall[("e2e", "p50")].formula_version == FORMULA_VERSION
    assert overall[("goodput_rate", "value")].unavailable_reason == "slo_not_configured"

    # single conforms (TPOT check is 0). drained misses TPOT. failed is in every
    # denominator and not conforming. cancelled is excluded, so determined is 3.
    assert overall[("request_goodput", "value")].value == pytest.approx(1 / duration)
    assert overall[("request_goodput", "value")].unit == "req/s"
    assert overall[("request_goodput", "value")].formula_version == "serving-goodput-v2"
    assert overall[("output_token_goodput", "value")].value == pytest.approx(1 / duration)
    assert overall[("output_token_goodput", "value")].unit == "tok/s"
    assert overall[("output_token_goodput", "value")].formula_version == "serving-goodput-v2"
    _assert_population(overall, "", 1, 3)
    _assert_population(overall, "ttft", 2, 3)
    _assert_population(overall, "tpot", 1, 3)
    _assert_population(overall, "e2el", 2, 3)
    assert overall[("goodput_slo_tpot_ms", "value")].value == pytest.approx(75.0)
    assert "slo_attainment_itl" not in {metric for metric, _statistic in overall}


async def test_objective_denominators_are_independent(stage_context):
    # (a) error is in each denominator and not conforming.
    # (a) cancel is excluded from every denominator.
    # (a) non-streaming success has E2E but no TTFT: out of the TTFT denominator,
    # still determined for E2EL.
    # (b) that missing TTFT also leaves the combined denominator, rather than failing it.
    settings = parse_settings({"goodput_slos": {"ttft": 500, "e2el": 2000}})
    turns = (
        _turn("ok", "succeeded", 1_000_000_000, 1_500_000_000, first=1_100_000_000, last=1_400_000_000, events=2, completion=10),
        _turn("nonstream", "succeeded", 2_000_000_000, 2_400_000_000, events=0, completion=4, mode="non_stream"),
        _turn("slow_ttft", "succeeded", 3_000_000_000, 3_900_000_000, first=3_800_000_000, last=3_850_000_000, events=2, completion=3),
        _turn("failed", "failed", 4_000_000_000, 4_100_000_000, first=4_050_000_000, last=4_080_000_000, events=2, completion=8),
        _turn("cancelled", "cancelled", 5_000_000_000, 5_200_000_000, first=5_050_000_000, last=5_100_000_000, events=2, completion=100),
    )
    overall, recorded = await _overall(stage_context, settings, turns)
    assert recorded["nonstream"].metrics["ttft"].availability == "unavailable"
    assert recorded["nonstream"].metrics["e2e"].availability == "available"
    _assert_population(overall, "ttft", 1, 3)
    _assert_population(overall, "e2el", 3, 4)
    _assert_population(overall, "", 1, 3)
    assert "slo_attainment_tpot" not in {metric for metric, _statistic in overall}


async def test_output_token_goodput_counts_only_combined_conforming_successes(stage_context):
    settings = parse_settings({"goodput_slos": {"e2el": 2000}})
    turns = (
        _turn("short", "succeeded", 1_000_000_000, 1_500_000_000, first=1_100_000_000, last=1_400_000_000, events=2, completion=5),
        _turn("long", "succeeded", 2_000_000_000, 2_800_000_000, first=2_100_000_000, last=2_600_000_000, events=3, completion=15),
        _turn("slow", "succeeded", 3_000_000_000, 6_000_000_000, first=3_100_000_000, last=5_000_000_000, events=4, completion=99),
        _turn("failed", "failed", 7_000_000_000, 7_100_000_000, first=7_050_000_000, last=7_080_000_000, events=2, completion=1000),
        _turn("cancelled", "cancelled", 8_000_000_000, 8_100_000_000, first=8_050_000_000, last=8_080_000_000, events=2, completion=500),
    )
    overall, _turns = await _overall(stage_context, settings, turns)
    duration = overall[("window_duration", "value")].value
    _assert_population(overall, "", 2, 4)
    _assert_population(overall, "e2el", 2, 4)
    assert overall[("request_goodput", "value")].value == pytest.approx(2 / duration)
    assert overall[("output_token_goodput", "value")].value == pytest.approx(20 / duration)
    assert overall[("workload_completion", "value")].value == pytest.approx(119 / duration)


async def test_output_token_goodput_zero_is_available_without_a_population(stage_context):
    zero = (
        _turn("empty", "succeeded", 1_000_000_000, 1_400_000_000, first=1_100_000_000, last=1_100_000_000, events=1, completion=0),
    )
    settings = parse_settings({"goodput_slos": {"e2el": 2000}})
    overall, _turns = await _overall(stage_context, settings, zero)
    point = overall[("output_token_goodput", "value")]
    assert point.availability == "available"
    assert point.value == 0.0
    assert overall[("slo_attainment", "value")].value == pytest.approx(1.0)

    breach = (
        _turn("slow", "succeeded", 1_000_000_000, 6_000_000_000, first=1_100_000_000, last=2_000_000_000, events=2, completion=10),
    )
    breached, _turns = await _overall(stage_context, settings, breach)
    assert breached[("output_token_goodput", "value")].availability == "available"
    assert breached[("output_token_goodput", "value")].value == 0.0
    assert breached[("slo_attainment", "value")].value == 0.0
    assert breached[("request_goodput", "value")].value == 0.0

    # No combined population: the only success has no TTFT. Token goodput stays
    # unavailable rather than 0, and does not reuse workload_completion.
    missing = (
        _turn("nonstream", "succeeded", 1_000_000_000, 1_400_000_000, events=0, completion=8, mode="non_stream"),
    )
    empty, _turns = await _overall(stage_context, parse_settings({"goodput_slos": {"ttft": 500}}), missing)
    assert empty[("output_token_goodput", "value")].availability == "unavailable"
    assert empty[("output_token_goodput", "value")].unavailable_reason == "no_determined_requests"
    assert empty[("output_token_goodput", "value")].value is None
    assert empty[("request_goodput", "value")].unavailable_reason == "no_determined_requests"
    assert empty[("slo_attainment_ttft", "value")].unavailable_reason == "no_determined_requests"
    assert empty[("slo_determined_ttft", "value")].value == 0
    assert empty[("workload_completion", "value")].value == pytest.approx(
        8 / empty[("window_duration", "value")].value
    )

    points = {
        point.metric: point
        for point in serving_goodput_points(
            "trial", "overall", [("succeeded", 100.0, 400.0, 4)], {"e2el": 2000.0}, 0,
        )
    }
    assert points["request_goodput"].unavailable_reason == "non_positive_duration"
    assert points["output_token_goodput"].unavailable_reason == "non_positive_duration"
    assert points["output_token_goodput"].value is None
    assert points["slo_attainment"].value == pytest.approx(1.0)
    assert serving_goodput_points("trial", "overall", [], {}, 10.0) == []


async def test_missing_usage_on_a_conforming_success_blocks_token_goodput(stage_context):
    """Nine output events on the missing-usage success are not a token count."""
    settings = parse_settings({"goodput_slos": {"e2el": 20000}})
    turns = (
        _turn("known", "succeeded", 1_000_000_000, 1_500_000_000, first=1_100_000_000, last=1_400_000_000, events=2, completion=20),
        _turn("missing", "succeeded", 2_000_000_000, 2_500_000_000, first=2_100_000_000, last=2_400_000_000, events=9, completion=None),
    )
    overall, recorded = await _overall(stage_context, settings, turns)
    assert recorded["missing"].metrics["output_tokens"].unavailable_reason == "usage_not_reported"
    point = overall[("output_token_goodput", "value")]
    assert point.availability == "unavailable"
    assert point.unavailable_reason == "usage_not_reported"
    assert point.value is None
    duration = overall[("window_duration", "value")].value
    assert overall[("request_goodput", "value")].value == pytest.approx(2 / duration)
    assert overall[("workload_completion", "value")].availability == "unavailable"


async def test_goodput_metrics_are_absent_without_the_flag(stage_context):
    overall, _turns = await _overall(stage_context, parse_settings({}), _sample_turns()[:1])
    names = {metric for metric, _statistic in overall}
    assert "request_goodput" not in names
    assert "output_token_goodput" not in names
    assert "slo_attainment" not in names
    assert "slo_conforming_ttft" not in names
    assert overall[("goodput_rate", "value")].unavailable_reason == "slo_not_configured"
    assert overall[("tpot", "p50")].formula_version == FORMULA_VERSION


async def test_goodput_rate_rules_stay_independent_of_serving_goodput(stage_context):
    settings = parse_settings({
        "goodput": {"rules": [{"metric": "e2e", "op": "le", "value": "1s"}]},
        "goodput_slos": {"e2el": 20000},
    })
    overall, _turns = await _overall(stage_context, settings, _sample_turns())
    duration = overall[("window_duration", "value")].value
    # rules: only the 0.5s success qualifies; admitted keeps the failure and cancel.
    assert overall[("goodput_qualified", "value")].value == 1
    assert overall[("goodput_rate", "value")].value == pytest.approx(1 / duration)
    assert overall[("goodput_percentage", "value")].value == pytest.approx(0.25)
    assert overall[("goodput_rate", "value")].formula_version == FORMULA_VERSION
    # serving e2el: both successes conform, the failure stays in the denominator,
    # and the cancellation does not.
    assert overall[("request_goodput", "value")].value == pytest.approx(2 / duration)
    assert overall[("request_goodput", "value")].formula_version == "serving-goodput-v2"
    _assert_population(overall, "", 2, 3)
