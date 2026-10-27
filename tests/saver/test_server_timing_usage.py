"""Saved usage stays a token map. Server timing bits are not token counts."""

import orjson

from perf_benchmark.plugins.saver.sqlite.entities import request_row


def test_request_usage_without_server_metrics_is_unchanged():
    usage = {"completion_tokens": 2, "prompt_tokens": 7}
    saved = orjson.loads(request_row({"attempts": 1}, usage, {})[-1])
    assert saved == usage


def test_request_usage_omits_internal_server_timing_bits():
    usage = {
        "completion_tokens": 2,
        "prompt_tokens": 7,
        "server_timing_seen": 1,
        "server_queue_time_ms_bits": 12,
        "server_ttft_ms_bits": 0,
    }
    saved = orjson.loads(request_row({"attempts": 1}, usage, {})[-1])
    assert saved == {"completion_tokens": 2, "prompt_tokens": 7}
