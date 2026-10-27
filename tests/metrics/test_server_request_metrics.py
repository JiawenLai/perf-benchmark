"""Optional vLLM #55809 server queue / server TTFT, public seconds.

These fields are per-request diagnostics. They do not replace client TTFT and
they stay out of the TTFT / ITL / TPOT / E2E formulas.
"""

import struct
from dataclasses import replace

import pytest

from perf_benchmark.plugins.metrics.standard.formulas import (
    itl_values,
    request_metrics,
    request_values,
)
from tests.metrics.test_serving_formulas import _stream

OUTPUT_CONTENT = 1
_NS = 1_000_000
_INTERNAL_USAGE_KEYS = frozenset(
    {
        "server_timing_seen",
        "server_queue_time_ms_bits",
        "server_ttft_ms_bits",
    }
)


def _ms_bits(milliseconds: float) -> int:
    return struct.unpack("<q", struct.pack("<d", milliseconds))[0]


def _locked_stream():
    start = 1_000_000_000
    first = start + 180 * _NS
    samples = tuple((first + index * 40 * _NS, 1, OUTPUT_CONTENT) for index in range(8))
    return _stream(
        first_ns=first,
        last_ns=samples[-1][0],
        response_completed_ns=start + 580 * _NS,
        output_event_count=8,
        response_samples=samples,
    )


def _with_server(item, queue_ms=None, ttft_ms=None, *, seen=True):
    usage = dict(item.usage)
    if seen:
        usage["server_timing_seen"] = 1
    if queue_ms is not None:
        usage["server_queue_time_ms_bits"] = _ms_bits(queue_ms)
    if ttft_ms is not None:
        usage["server_ttft_ms_bits"] = _ms_bits(ttft_ms)
    return replace(item, usage=usage)


def test_server_metrics_are_public_seconds_and_do_not_change_client_clocks():
    item = _locked_stream()
    plain_values = request_values(item)
    plain = request_metrics(item, plain_values)
    timed = _with_server(item, 12.5, 85.2)
    values = request_values(timed)
    public = request_metrics(timed, values)

    assert values["ttft"] == plain_values["ttft"] == pytest.approx(180.0)
    assert values["tpot"] == plain_values["tpot"] == pytest.approx(40.0)
    assert values["e2e"] == plain_values["e2e"] == pytest.approx(580.0)
    assert tuple(itl_values(timed)) == tuple(itl_values(item))
    for name in ("ttft", "tpot", "e2e"):
        assert public[name] == plain[name]
    assert "server_queue_time" not in plain
    assert "server_ttft" not in plain
    assert public["ttft"].statistics["value"] == pytest.approx(0.180)
    assert public["server_queue_time"].unit == "s"
    assert public["server_ttft"].unit == "s"
    assert public["server_queue_time"].statistics["value"] == pytest.approx(12.5 / 1000)
    assert public["server_ttft"].statistics["value"] == pytest.approx(85.2 / 1000)
    assert public["server_queue_time"].source == "server_per_request_metrics"
    assert public["server_queue_time"].availability == "available"
    assert set(request_values(timed)) == set(plain_values)


def test_zero_milliseconds_stay_zero_seconds():
    public = request_metrics(
        _with_server(_locked_stream(), 0.0, 0.0),
        request_values(_locked_stream()),
    )
    assert public["server_queue_time"].statistics["value"] == 0.0
    assert public["server_ttft"].statistics["value"] == 0.0
    assert public["server_queue_time"].availability == "available"


def test_missing_server_side_is_null_and_neither_side_omits_both():
    one = request_metrics(
        _with_server(_locked_stream(), queue_ms=12.5),
        request_values(_locked_stream()),
    )
    assert one["server_queue_time"].statistics["value"] == pytest.approx(0.0125)
    assert one["server_ttft"].statistics["value"] is None
    assert one["server_ttft"].availability == "unavailable"
    assert one["server_ttft"].unavailable_reason == "server_metric_not_reported"
    absent = request_metrics(_locked_stream(), request_values(_locked_stream()))
    assert "server_queue_time" not in absent
    assert "server_ttft" not in absent
    stray = _with_server(_locked_stream(), queue_ms=12.5, ttft_ms=1.0, seen=False)
    omitted = request_metrics(stray, request_values(stray))
    assert "server_queue_time" not in omitted
    assert "server_ttft" not in omitted


def test_internal_usage_keys_match_the_saver_strip_set():
    from perf_benchmark.plugins.metrics.standard.formulas import SERVER_TIMING_USAGE_KEYS
    from perf_benchmark.plugins.saver.sqlite.entities import SERVER_TIMING_USAGE_KEYS as saved

    assert SERVER_TIMING_USAGE_KEYS == saved == _INTERNAL_USAGE_KEYS
