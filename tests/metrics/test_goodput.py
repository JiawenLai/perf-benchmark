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

    assert result.request_goodput == pytest.approx(reference[0]) == pytest.approx(0.2)
    assert result.slo_attainment == pytest.approx(reference[1]) == pytest.approx(0.5)
    assert result.slo_attainment_by_metric == pytest.approx(reference[2])
    assert result.slo_attainment_by_metric["ttft"] == pytest.approx(0.75)
    assert result.slo_attainment_by_metric["tpot"] == pytest.approx(0.5)
    assert result.slo_attainment_by_metric["e2el"] == pytest.approx(0.75)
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


async def test_serving_goodput_uses_sent_and_does_not_rewrite_tpot(stage_context):
    settings = parse_settings({"goodput_slos": {"ttft": 2000, "tpot": 75, "e2el": 20000}})
    overall, turns = await _overall(stage_context, settings, _sample_turns())
    duration = overall[("window_duration", "value")].value
    sent = 4

    single_tpot = turns["single"].metrics["tpot"]
    assert single_tpot.availability == "unavailable"
    assert all(value is None for value in single_tpot.statistics.values())
    assert turns["drained"].metrics["tpot"].statistics["value"] == pytest.approx(50.0)
    assert overall[("tpot", "p50")].formula_version == FORMULA_VERSION
    assert overall[("goodput_rate", "value")].unavailable_reason == "slo_not_configured"

    assert overall[("request_goodput", "value")].value == pytest.approx(1 / duration)
    assert overall[("request_goodput", "value")].unit == "req/s"
    assert overall[("request_goodput", "value")].formula_version == "serving-goodput-v1"
    assert overall[("slo_attainment", "value")].value == pytest.approx(1 / sent)
    assert overall[("slo_attainment_ttft", "value")].value == pytest.approx(2 / sent)
    assert overall[("slo_attainment_tpot", "value")].value == pytest.approx(1 / sent)
    assert overall[("slo_attainment_e2el", "value")].value == pytest.approx(2 / sent)
    assert overall[("goodput_slo_tpot_ms", "value")].value == pytest.approx(75.0)
    assert overall[("slo_attainment", "value")].expected_sample_count == sent


async def test_goodput_metrics_are_absent_without_the_flag(stage_context):
    overall, _turns = await _overall(stage_context, parse_settings({}), _sample_turns()[:1])
    assert "request_goodput" not in {metric for metric, _statistic in overall}
    assert overall[("goodput_rate", "value")].unavailable_reason == "slo_not_configured"
    assert overall[("tpot", "p50")].formula_version == FORMULA_VERSION
