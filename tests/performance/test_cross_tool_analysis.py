from benchmarks.cross_tool_analyze import canonical, percentile
from benchmarks.cross_tool_compare import expected_service_failure
from copy import deepcopy


def test_native_distribution_units_are_converted_without_rewriting_source():
    guide = {"native_statistics": {"percentiles": {"p99": 0.646}}, "scale_to_comparison_unit": 1000}
    aiperf = {"native_statistics": {"p99": 0.462}, "scale_to_comparison_unit": 1000}
    vllm = {"native_statistics": {"p99_ttft_ms": 184.9}, "scale_to_comparison_unit": 1}
    ours = {"stats": {"p99": 188.1}}
    assert percentile(guide, 99) == 646
    assert percentile(aiperf, 99) == 462
    assert percentile(vllm, 99) == 184.9
    assert percentile(ours, 99) == 188.1
    assert guide["native_statistics"]["percentiles"]["p99"] == 0.646


def test_native_unavailable_values_are_not_fabricated():
    normalized = canonical({"tool": "evalscope", "requests_total": 20, "requests_succeeded": 16, "requests_failed": 4, "ttft_mean_ms": None, "e2e_mean_ms": 462, "e2e_p99_ms": 470})
    assert "ttft_ms" not in normalized["metrics"]
    assert normalized["counts"]["failed"] == 4
    assert percentile(normalized["metrics"]["e2e_ms"], 99) == 470


def test_expected_http_failures_cannot_hide_infrastructure_failure():
    formal = {"run": {"status": "failed", "error": "HTTP 500: upstream request rejected"}, "trials": [{"execution_status": "succeeded"}], "attempts": [{"status": "succeeded"} for _ in range(16)] + [{"status": "failed", "error_origin": "service", "measurements": {"http_status": 500}} for _ in range(4)]}
    counts = {"submitted": 20, "succeeded": 16, "failed": 4, "cancelled": 0}
    server = {"measured": 20, "succeeded": 16, "failed": 4, "cancelled": 0}
    assert expected_service_failure(formal, counts, server, 20)
    infrastructure = deepcopy(formal)
    infrastructure["trials"][0]["execution_status"] = "failed"
    assert not expected_service_failure(infrastructure, counts, server, 20)
    infrastructure = deepcopy(formal)
    infrastructure["attempts"][-1]["error_origin"] = "transport"
    assert not expected_service_failure(infrastructure, counts, server, 20)
    assert not expected_service_failure(formal, counts, {**server, "cancelled": 1}, 20)
