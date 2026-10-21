"""Lock TTFT / ITL / TPOT timing points against serving-benchmark formulas.

vLLM bench serve and SGLang bench_serving write TPOT as
``(latency - ttft) / (output_tokens - 1)``. vLLM's latency is the last choices
frame, not this project's protocol completion. On a stream whose choices frames
are the text events, that shape equals the content-span TPOT.
"""

from dataclasses import replace

import pytest

from perf_benchmark.plugins.metrics.standard.formulas import (
    itl_values,
    request_itl,
    request_metrics,
    request_values,
)
from tests.metrics.test_groups import fact

OUTPUT_CONTENT = 1
OUTPUT_TOOL = 4
_NS = 1_000_000


def _stream(**overrides):
    start = 1_000_000_000
    item = fact("serving", prompt=32, completion=8, start=start)
    return replace(item, request_ns=start, **overrides)


def test_tpot_uses_content_span_not_protocol_completion():
    start = 1_000_000_000
    first = start + 180 * _NS
    samples = tuple((first + index * 40 * _NS, 1, OUTPUT_CONTENT) for index in range(8))
    last = samples[-1][0]
    done = start + 580 * _NS
    item = _stream(
        first_ns=first,
        last_ns=last,
        response_completed_ns=done,
        output_event_count=8,
        response_samples=samples,
    )

    values = request_values(item)
    intervals = tuple(itl_values(item))

    assert values["ttft"] == pytest.approx(180.0)
    assert values["time_to_last_output"] == pytest.approx(460.0)
    assert values["response_drain"] == pytest.approx(120.0)
    assert values["e2e"] == pytest.approx(580.0)
    assert values["tpot"] == pytest.approx((460.0 - 180.0) / 7)
    assert values["tpot"] == pytest.approx(40.0)
    protocol_tpot = (values["e2e"] - values["ttft"]) / 7
    assert protocol_tpot == pytest.approx(400.0 / 7)
    assert values["tpot"] != pytest.approx(protocol_tpot)
    assert intervals == pytest.approx((40.0,) * 7)
    assert request_itl(item, intervals).statistics == {"am": pytest.approx(40.0)}

    public = request_metrics(item, values)
    assert public["ttft"].statistics["value"] == pytest.approx(0.180)
    assert public["ttft"].unit == "s"
    assert public["e2e"].statistics["value"] == pytest.approx(0.580)
    assert public["tpot"].statistics["value"] == pytest.approx(40.0)
    assert public["tpot"].unit == "ms"
    assert public["tpot"].source == "protocol_output_event+server_usage"
    assert "tpot_e2el" not in public


def test_vllm_e2el_minus_ttft_matches_content_span_when_choices_are_text():
    """vLLM E2EL stops on the last choices frame.

    The locked sample's eight text events are those frames, and ``[DONE]`` is
    later. ``(E2EL - TTFT) / (output_tokens - 1)`` is then 40 ms. Protocol
    completion is a different clock and is not published as a second TPOT.
    """
    start = 1_000_000_000
    first = start + 180 * _NS
    samples = tuple((first + index * 40 * _NS, 1, OUTPUT_CONTENT) for index in range(8))
    item = _stream(
        first_ns=first,
        last_ns=samples[-1][0],
        response_completed_ns=start + 580 * _NS,
        output_event_count=8,
        response_samples=samples,
    )

    values = request_values(item)
    vllm_e2el_ms = values["time_to_last_output"]
    vllm_tpot = (vllm_e2el_ms - values["ttft"]) / (item.usage["completion_tokens"] - 1)

    assert vllm_e2el_ms == pytest.approx(460.0)
    assert vllm_tpot == pytest.approx(40.0)
    assert values["tpot"] == pytest.approx(vllm_tpot)
    assert (values["e2e"] - values["ttft"]) / 7 == pytest.approx(400.0 / 7)
    assert values["tpot"] != pytest.approx((values["e2e"] - values["ttft"]) / 7)


def test_non_streaming_does_not_copy_total_latency_into_ttft():
    start = 1_000_000_000
    item = replace(
        fact("json", mode="non_stream", prompt=32, completion=8, start=start),
        request_ns=start,
        first_ns=None,
        last_ns=None,
        response_completed_ns=start + 250 * _NS,
        output_event_count=0,
        response_samples=(),
    )

    values = request_values(item)
    metrics = request_metrics(item, values)

    assert values["e2e"] == pytest.approx(250.0)
    assert values["time_to_last_output"] == pytest.approx(250.0)
    assert values["ttft"] is None
    assert values["tpot"] is None
    assert tuple(itl_values(item)) == ()
    assert metrics["ttft"].unavailable_reason == "non_streaming_response"
    assert metrics["tpot"].unavailable_reason == "non_streaming_response"
    assert metrics["e2e"].statistics["value"] == pytest.approx(0.250)
    assert request_itl(item, ()).unavailable_reason == "non_streaming_response"


def test_single_completion_token_is_not_zero_tpot():
    item = _stream(
        first_ns=1_000_000_000 + 180 * _NS,
        last_ns=1_000_000_000 + 220 * _NS,
        response_completed_ns=1_000_000_000 + 220 * _NS,
        output_event_count=2,
        response_samples=(
            (1_000_000_000 + 180 * _NS, 1, OUTPUT_CONTENT),
            (1_000_000_000 + 220 * _NS, 1, OUTPUT_CONTENT),
        ),
    )
    item = replace(item, usage={"prompt_tokens": 32, "completion_tokens": 1})

    values = request_values(item)
    metrics = request_metrics(item, values)

    assert values["ttft"] == pytest.approx(180.0)
    assert values["tpot"] is None
    assert metrics["tpot"].availability == "unavailable"
    assert metrics["tpot"].unavailable_reason == "insufficient_output_tokens"
    assert metrics["tpot"].statistics["am"] is None


def test_missing_usage_is_not_replaced_by_event_count():
    item = replace(
        _stream(
            first_ns=1_000_000_000 + 180 * _NS,
            last_ns=1_000_000_000 + 460 * _NS,
            response_completed_ns=1_000_000_000 + 460 * _NS,
            output_event_count=8,
            response_samples=tuple(
                (1_000_000_000 + (180 + index * 40) * _NS, 1, OUTPUT_CONTENT)
                for index in range(8)
            ),
        ),
        usage={},
    )

    values = request_values(item)
    metrics = request_metrics(item, values)

    assert values["ttft"] == pytest.approx(180.0)
    assert values["tpot"] is None
    assert metrics["output_tokens"].unavailable_reason == "usage_not_reported"
    assert metrics["tpot"].unavailable_reason == "usage_not_reported"
    assert metrics["output_tokens"].statistics["am"] is None


def test_same_timestamp_interval_stays_zero():
    start = 1_000_000_000
    item = _stream(
        first_ns=start + 10 * _NS,
        last_ns=start + 10 * _NS,
        response_completed_ns=start + 10 * _NS,
        output_event_count=2,
        response_samples=(
            (start + 10 * _NS, 1, OUTPUT_CONTENT),
            (start + 10 * _NS, 4, OUTPUT_TOOL),
        ),
    )
    assert tuple(itl_values(item)) == (0.0,)


def test_tool_bits_start_ttft_without_making_token_metrics():
    start = 1_000_000_000
    first = start + 180 * _NS
    item = _stream(
        output_kind="non_text",
        first_ns=first,
        last_ns=first + 40 * _NS,
        response_completed_ns=first + 40 * _NS,
        output_event_count=2,
        response_samples=(
            (first, 0, OUTPUT_TOOL),
            (first + 40 * _NS, 2, OUTPUT_TOOL),
        ),
    )
    values = request_values(item)
    metrics = request_metrics(item, values)
    assert values["ttft"] == pytest.approx(180.0)
    assert tuple(itl_values(item)) == pytest.approx((40.0,))
    assert request_itl(item, tuple(itl_values(item))).availability == "available"
    assert values["tpot"] is None
    assert metrics["ttft"].availability == "available"
    assert metrics["tpot"].unavailable_reason == "non_text_output"
    assert metrics["prefill_throughput"].unavailable_reason == "non_text_output"
