import json
import math
from pathlib import Path

import pytest

from benchmarks.cross_tool_runners.normalize_clients import _count, normalize_guidellm


@pytest.mark.parametrize("value", [7993.999999999999, 7994.000000000001])
def test_one_ulp_native_summary_noise_is_an_integer_count(value):
    assert _count(value) == 7994


@pytest.mark.parametrize("value", [0, 0.0, -0.0, 7994, 7994.0, 2**53 + 1])
def test_exact_native_counts_preserve_zero_and_integer_precision(value):
    expected = value if isinstance(value, int) else int(value)
    result = _count(value)
    assert result == expected
    assert type(result) is int


@pytest.mark.parametrize("value", [None, True, False, float("nan"), float("inf"), -float("inf"), "0"])
def test_unavailable_native_counts_do_not_become_zero(value):
    assert _count(value) is None


@pytest.mark.parametrize("value", [
    -1, -1.0, 1.5, 7994.00000001, 10**12 + 0.01,
    math.nextafter(math.nextafter(7994.0, -math.inf), -math.inf),
    math.nextafter(math.nextafter(7994.0, math.inf), math.inf),
    math.nextafter(0.0, math.inf),
    2**51 + 0.5,
])
def test_real_fractional_negative_and_more_than_one_ulp_counts_are_rejected(value):
    with pytest.raises(ValueError, match="Invalid native count"):
        _count(value)


def test_recorded_guidellm_float_total_keeps_native_report_and_incomplete_cohort(tmp_path):
    fixture = Path(__file__).with_name("fixtures") / "guidellm_ulp_native.json"
    original = fixture.read_bytes()
    (tmp_path / "benchmarks.json").write_bytes(original)
    (tmp_path / "scenario.json").write_text(json.dumps({"spec": {"backend": {"stream": True}}}))

    native = json.loads(original)["benchmarks"][0]
    raw_total = native["metrics"]["prompt_token_count"]["successful"]["total_sum"]
    assert raw_total == 7993.999999999999
    assert sum(row["prompt_tokens"] for row in native["requests"]["successful"]) == 7994

    result = normalize_guidellm(tmp_path)

    assert result["counts"] == {
        "submitted": 15, "succeeded": 15, "failed": 0, "incomplete": 0,
        "input_tokens": 7994, "output_tokens": 1920,
    }
    assert result["measured_counts"]["total"] == 15
    assert result["native_completion"]["processing_requests"] == 1
    assert result["metrics"]["e2e_ms"]["value"] == native["metrics"]["request_latency"]["successful"]["mean"] * 1000
    assert result["metrics"]["output_token_throughput"]["value"] == native["metrics"]["output_tokens_per_second"]["successful"]["mean"]
    assert (tmp_path / "benchmarks.json").read_bytes() == original
