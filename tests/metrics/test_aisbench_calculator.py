from dataclasses import fields, replace
from types import SimpleNamespace

import duckdb
import pytest

from perf_benchmark.plugins.metrics.standard.aisbench.calculator import (
    Calculator,
    RequestObservation,
)


@pytest.fixture
def calc(tmp_path):
    with duckdb.connect(config={"threads": 1, "temp_directory": str(tmp_path)}) as db:
        yield Calculator(db)


def request(start, points, *, prompt=8, output=3, streaming=True):
    return RequestObservation(
        succeeded=True, start_ns=start, points_ns=points, streaming=streaming,
        input_tokens=prompt, output_tokens=output,
    )


S = 1_000_000_000


def test_window_with_unobserved_frame_clock_preserves_counts():
    from perf_benchmark.plugins.metrics.standard.aisbench import Profile
    from tests.metrics.test_groups import fact

    with duckdb.connect() as db:
        profile = Profile(db)
        profile.consume([fact("unknown-frames")])
        trial = SimpleNamespace(trial_id="trial", load_profile=SimpleNamespace(max_concurrency=1))
        points, windows, _ = profile.trial_report(trial)
    assert all(w.availability == "unavailable" and w.unavailable_reason == "time_points_unavailable" for w in windows)
    total = {p.metric: p for p in points if p.window == "aisbench_total" and p.statistic == "value"}
    assert total["Success Requests"].value == 1
    assert total["Benchmark Duration"].value is None


@pytest.mark.parametrize(("last", "expected"), [(None, None), ({"prompt_tokens": 9, "completion_tokens": 12}, 12)])
def test_unknown_attempt_usage_invalidates_carry_until_replaced(last, expected):
    from perf_benchmark.pipeline.results.measurement import AttemptFact
    from perf_benchmark.plugins.metrics.standard.aisbench import Profile
    from tests.metrics.test_groups import fact

    first = fact("retry", status="failed")
    values = {field.name: getattr(first, field.name) for field in fields(first)}
    known = replace(AttemptFact(**values), response_frame_ns=(150,),
                    response_frame_usage={"prompt_tokens": 7, "completion_tokens": 8})
    final = replace(fact("retry"), response_frame_ns=(180, 200), response_frame_usage=last,
                    response_frame_retokenized={"prompt_tokens": 1, "completion_tokens": 2})
    with duckdb.connect() as db:
        profile = Profile(db)
        profile.consume([known, AttemptFact(**values)])
        profile.consume([final])
        report = profile.calculator.summarize("trial", "total", 1)
    assert report.common.get("Total Generated Tokens") == expected
    assert report.common["Success Requests"] == 1


def test_total_uses_successful_time_bounds_and_native_sample_denominators(calc):
    calc.add("t", [RequestObservation(False), request(S, (S + S // 8, S + S // 8, S + 5 * S // 8))])
    calc.add("t", [request(2 * S, (2 * S + S // 4,), prompt=4, output=1)])
    report = calc.summarize("t", "total", 3)

    assert (report.start_ns, report.end_ns) == (S, 2 * S + S // 4)
    assert report.common == {
        "Benchmark Duration": 1250.0, "Total Requests": 3, "Failed Requests": 1,
        "Success Requests": 2, "Concurrency": 0.7, "Max Concurrency": 3,
        "Request Throughput": 1.6, "Total Input Tokens": 12, "Total Generated Tokens": 4,
        "Input Token Throughput": 9.6, "Output Token Throughput": 3.2,
        "Total Token Throughput": 12.8,
    }
    assert report.request["E2EL"]["Average"] == 437.5
    assert report.request["TTFT"]["Average"] == 187.5
    assert report.request["TPOT"]["Average"] == 125.0
    assert report.request["TPOT"]["N"] == 1
    assert report.request["ITL"] == {
        "Average": 250.0, "Min": 0.0, "Max": 500.0, "Median": 250.0,
        "P75": 375.0, "P90": 450.0, "P99": 495.0, "N": 1,
    }
    assert report.request["InputTokens"]["N"] == 2
    assert report.request["OutputTokens"]["P75"] == 2.5
    assert report.request["PrefillTokenThroughput"]["Average"] == 40.0
    assert report.request["OutputTokenThroughput"]["Average"] == 4.4
    assert report.reasons == {}


def test_request_seconds_round_before_conversion_but_duration_rounds_in_ms(calc):
    calc.add("t", [request(0, (140_001,), output=1)])
    report = calc.summarize("t", "total", 1)
    assert report.request["E2EL"]["Average"] == 0.1
    assert report.common["Benchmark Duration"] == 0.14
    assert report.reasons == {"ITL": "aisbench_no_itl", "TPOT": "aisbench_zero_tpot"}


def test_common_duration_and_rate_use_numpy_scalar_rounding_at_halfway_values(calc):
    calc.add("short", [request(0, (250,))])
    assert calc.summarize("short", "total", 1).common["Benchmark Duration"] == 0.0002
    calc.add("long", [request(0, (S,)), request(319 * S, (320 * S,))])
    report = calc.summarize("long", "total", 1)
    assert report.common["Request Throughput"] == 0.0062
    assert report.common["Concurrency"] == 0.0062


def test_long_uptime_preserves_native_float_clock_ties_for_requests_and_stable_selection(calc):
    base = 2**53
    # These two distinct eight-byte nanosecond timestamps round to the same
    # native seconds when divided by 1_000_000_000 before conversion to float64.
    calc.add("short", [request(base + 2, (base + 3,))])
    short = calc.summarize("short", "total", 1)
    assert short.reasons["Request Throughput"] == "aisbench_positive_infinity"
    calc.add("stable", [
        request(base - 2 * S, (base + S,)), request(base - S, (base + 3,)),
        request(base + 2, (base + 2 * S,), prompt=19),
    ])
    stable = calc.summarize("stable", "stable", 2)
    assert (stable.start_ns, stable.end_ns) == (base + 2, base + 2)
    assert stable.common["Total Input Tokens"] == 19


def test_large_interval_distribution_uses_every_interval_including_zeros(calc):
    # Two requests contribute very different numbers of inter-frame intervals.
    # The zero interval enters the pooled distribution, and only the other
    # request contributes to the native ITL N.
    points = range(1_000_000, 65_540_000_000, 1_000_000)
    calc.add("t", [request(0, points), request(0, (S, S))])
    report = calc.summarize("t", "total", 2)
    assert report.request["ITL"] == {
        "Average": 1.0, "Min": 0.0, "Max": 1.0, "Median": 1.0,
        "P75": 1.0, "P90": 1.0, "P99": 1.0, "N": 1,
    }


def test_stable_ties_follow_original_request_order_and_count_compacted_status_indices(calc):
    a = request(0, (5 * S,), prompt=1)
    b = request(S, (2 * S,), prompt=2)
    c = request(2 * S, (4 * S,), prompt=3)
    d = request(3 * S, (6 * S,), prompt=4)
    e = request(4 * S, (7 * S,), prompt=5)
    calc.add("t", [a, b, RequestObservation(False), c, d, e])
    report = calc.summarize("t", "stable", 2)
    assert (report.start_ns, report.end_ns) == (2 * S, 5 * S)
    assert report.common["Total Requests"] == 3
    assert report.common["Failed Requests"] == 1
    assert report.common["Success Requests"] == 2
    assert report.common["Total Input Tokens"] == 12
    assert report.common["Concurrency"] == 2
    assert report.common["Request Throughput"] == 0.6667
    assert report.request["InputTokens"]["N"] == 2
    # With the tied start inserted before B's end, concurrency jumps above 2
    # and subsequently only returns to 2 on end events.
    calc.add("reordered", [a, c, b, d, e])
    assert calc.summarize("reordered", "stable", 2).error == "stable_stage_not_found"


def test_zero_width_stable_interval_keeps_finite_native_results(calc):
    calc.add("t", [request(0, (S,)), request(2 * S, (3 * S,))])
    report = calc.summarize("t", "stable", 1)
    assert (report.start_ns, report.end_ns) == (2 * S, 2 * S)
    assert report.common["Benchmark Duration"] == 0
    assert report.common["Concurrency"] == 1
    assert report.common["Total Input Tokens"] == 8
    assert report.request["E2EL"]["Average"] == 1000
    assert "Request Throughput" not in report.common
    assert report.reasons["Request Throughput"] == "aisbench_positive_infinity"
    for name in ("Input Token Throughput", "Output Token Throughput", "Total Token Throughput"):
        assert name not in report.common
        assert report.reasons[name] == "zero_duration"


def test_zero_width_with_no_selected_success_preserves_native_nan_request_rate(calc):
    calc.add("t", [request(0, (S,)), RequestObservation(False), request(2 * S, (3 * S,))])
    report = calc.summarize("t", "stable", 1)
    assert report.common["Success Requests"] == 0
    assert report.common["Concurrency"] == 1
    assert report.reasons["Request Throughput"] == "aisbench_nan"
    assert report.request["E2EL"]["N"] == 0


def test_retokenization_counts_the_selected_successful_details_in_each_stage(calc):
    first = replace(request(0, (S,), prompt=5, output=1),
                    input_retokenization_required=True, output_retokenization_required=True)
    second = replace(request(2 * S, (3 * S,), prompt=7, output=None), output_retokenization_required=True)
    third = replace(request(4 * S, (5 * S,), prompt=1, output=2), output_retokenization_required=True)
    failed = RequestObservation(False, input_retokenization_required=True, output_retokenization_required=True)
    calc.add("t", [first, failed, second, third])
    total = calc.summarize("t", "total", 1)
    stable = calc.summarize("t", "stable", 1)
    assert (total.input_retokenizations, total.output_retokenizations) == (1, 3)
    assert (stable.input_retokenizations, stable.output_retokenizations) == (0, 2)
    assert stable.common["Success Requests"] == 1  # mixed-status indexing of the native N
    assert stable.common["Total Input Tokens"] == 8
    assert "Total Generated Tokens" not in stable.common
    assert stable.request["OutputTokens"] == {"N": 1}


@pytest.mark.parametrize("recovered", [None, 0, 5])
def test_ttft_zero_and_no_decode_do_not_attribute_stream_metrics_to_tokenizer(calc, recovered):
    zero = replace(request(0, (0,), prompt=recovered, output=recovered),
                   input_retokenization_required=True, output_retokenization_required=True)
    nonstream = replace(request(4 * S, (5 * S,), streaming=False),
                        input_retokenization_required=True, output_retokenization_required=True)
    calc.add("t", [zero, request(S, (2 * S, 3 * S)), nonstream])
    report = calc.summarize("t", "total", 2)
    assert (report.input_retokenizations, report.output_retokenizations) == (2, 2)
    assert report.request["PrefillTokenThroughput"]["Average"] == 2.6667
    assert report.request["TPOT"]["Average"] == 166.7
    assert report.prefill_uses_tokenizer is False
    assert report.tpot_uses_tokenizer is False


def test_tokenizer_provenance_tracks_selected_positive_prefill_and_decode_intervals(calc):
    # The recovered one-token count determines that a positive decode interval
    # contributes zero TPOT. The stable window excludes that first request.
    first = replace(request(0, (S, 2 * S), prompt=5, output=1),
                    input_retokenization_required=True, output_retokenization_required=True)
    calc.add("t", [first, request(3 * S, (4 * S, 5 * S)), request(6 * S, (7 * S, 8 * S))])
    total = calc.summarize("t", "total", 1)
    stable = calc.summarize("t", "stable", 1)
    assert total.prefill_uses_tokenizer is True
    assert total.tpot_uses_tokenizer is True
    assert stable.prefill_uses_tokenizer is False
    assert stable.tpot_uses_tokenizer is False


def test_invalid_usage_reasons_follow_each_formulas_actual_dependencies(calc):
    invalid = replace(request(0, (S, 2 * S), prompt=None, output=None),
                      invalid_input_usage=True, invalid_output_usage=True)
    calc.add("invalid", [invalid, request(2 * S, (3 * S, 4 * S))])
    report = calc.summarize("invalid", "total", 1)
    for name in ("InputTokens", "PrefillTokenThroughput", "Total Input Tokens", "Input Token Throughput"):
        assert report.reasons[name] == "invalid_input_usage"
    for name in ("OutputTokens", "TPOT", "OutputTokenThroughput", "Total Generated Tokens",
                 "Output Token Throughput"):
        assert report.reasons[name] == "invalid_output_usage"
    assert report.request["TPOT"] == {"N": 2}
    assert report.request["TTFT"]["Average"] == 1000
    # The invalid row's zero TTFT and decode interval contribute exact zeros.
    zero = replace(invalid, points_ns=(0,))
    ordinary_missing = request(0, (S, 2 * S), prompt=None, output=None)
    calc.add("mixed", [zero, ordinary_missing])
    mixed = calc.summarize("mixed", "total", 1)
    assert mixed.reasons["InputTokens"] == "invalid_input_usage"
    assert mixed.reasons["OutputTokens"] == "invalid_output_usage"
    assert mixed.reasons["PrefillTokenThroughput"] == "input_tokens_unavailable"
    assert mixed.reasons["TPOT"] == "output_tokens_unavailable"
    calc.add("clock", [replace(invalid, points_ns=None)])
    clock = calc.summarize("clock", "total", 1)
    for name in ("PrefillTokenThroughput", "TPOT", "OutputTokenThroughput"):
        assert clock.reasons[name] == "time_points_unavailable"
    calc.add("no_duration", [replace(invalid, points_ns=(0,))])
    no_duration = calc.summarize("no_duration", "total", 1)
    for name in ("Input Token Throughput", "Output Token Throughput", "Total Token Throughput"):
        assert no_duration.reasons[name] == "zero_duration"
    calc.add("combined", [replace(invalid, invalid_input_usage=False)])
    assert calc.summarize("combined", "total", 1).reasons["Total Token Throughput"] == "invalid_output_usage"


def test_unknown_tokens_preserve_n_only_when_the_upstream_row_will_exist(calc):
    calc.add("t", [request(0, (S, 2 * S), prompt=None, output=None)])
    report = calc.summarize("t", "total", 1)
    for name in ("InputTokens", "OutputTokens", "OutputTokenThroughput", "PrefillTokenThroughput"):
        assert report.request[name] == {"N": 1}
    assert "TPOT" not in report.request  # one possible recovered count is 1, which suppresses the row
    calc.add("t", [request(0, (2 * S, 3 * S), output=2)])
    report = calc.summarize("t", "total", 2)
    assert report.request["TPOT"] == {"N": 2}  # one positive measured TPOT establishes presence
    assert report.reasons["TPOT"] == "output_tokens_unavailable"
    calc.add("one_frame", [request(0, (S,), output=None)])
    one_frame = calc.summarize("one_frame", "total", 1)
    assert "TPOT" not in one_frame.request
    assert one_frame.reasons["TPOT"] == "aisbench_zero_tpot"


def test_zero_latency_preserves_finite_and_nonfinite_native_statistics_separately(calc):
    calc.add("mixed", [request(0, (0,)), request(0, (S,))])
    report = calc.summarize("mixed", "total", 2)
    assert report.request["OutputTokenThroughput"] == {"Min": 3.0, "N": 2}
    for stat in ("Max", "Average"):
        assert report.stat_reasons["OutputTokenThroughput", stat] == "aisbench_positive_infinity"
    for stat in ("Median", "P75", "P90", "P99"):
        assert report.stat_reasons["OutputTokenThroughput", stat] == "aisbench_nan"
    calc.add("empty", [request(0, (0,), output=0)])
    report = calc.summarize("empty", "total", 1)
    assert report.common["Benchmark Duration"] == 0
    assert report.reasons["Concurrency"] == "aisbench_nan"
    assert report.reasons["Request Throughput"] == "aisbench_positive_infinity"
    assert report.request["OutputTokenThroughput"] == {"N": 1}
    assert set(report.stat_reasons.values()) == {"aisbench_nan"}


def test_first_nonempty_all_zero_interval_array_suppresses_pooled_itl(calc):
    calc.add("t", [
        request(0, (S,)), request(0, (S, S)), request(0, (S, 2 * S)),
    ])
    report = calc.summarize("t", "total", 3)
    assert "ITL" not in report.request
    assert report.reasons["ITL"] == "aisbench_no_itl"
    assert report.request["TPOT"]["N"] == 1


def test_nonstream_zero_tokens_and_zero_fallback_values(calc):
    calc.add("t", [request(0, (S,), prompt=0, output=0, streaming=False)])
    report = calc.summarize("t", "total", None)
    assert report.request["InputTokens"]["Average"] == 0
    assert report.request["OutputTokenThroughput"]["Average"] == 0
    assert report.common["Total Token Throughput"] == 0
    assert report.reasons == {
        "TTFT": "aisbench_zero_ttft", "PrefillTokenThroughput": "aisbench_zero_ttft",
        "ITL": "aisbench_no_itl", "TPOT": "aisbench_zero_tpot",
        "Max Concurrency": "max_concurrency_unavailable",
    }
    assert calc.summarize("t", "stable", None).error == "max_concurrency_unavailable"


def test_missing_provenance_does_not_shrink_population_or_invent_tokens(calc):
    calc.add("t", [request(0, (S, 2 * S,)), request(S, None, prompt=None, output=0)])
    report = calc.summarize("t", "total", 2)
    assert report.common["Success Requests"] == 2
    assert report.common["Total Generated Tokens"] == 3
    assert report.request["OutputTokens"]["N"] == 2
    for name in ("InputTokens", "Total Input Tokens"):
        assert report.reasons[name] == "input_tokens_unavailable"
    for name in ("E2EL", "Benchmark Duration", "Concurrency"):
        assert report.reasons[name] == "time_points_unavailable"
    assert calc.summarize("t", "stable", 2).error == "time_points_unavailable"


def test_release_removes_only_one_trial(calc):
    calc.add("one", [request(0, (S,))])
    calc.add("two", [RequestObservation(False)])
    assert calc.summarize("two", "total", 1).error == "all_requests_failed"
    calc.release("two")
    assert calc.summarize("one", "total", 1).common["Success Requests"] == 1
    calc.add("two", [request(0, (S,))])
    assert calc.summarize("two", "total", 1).common["Total Requests"] == 1
