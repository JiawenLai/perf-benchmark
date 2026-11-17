from perf_benchmark.app.results.projections import cache_warmup_summary
from perf_benchmark.app.control_config import config_summary
import yaml


def warmup_metadata():
    return {"preparation": {
        "duration_ms": 100, "planning_duration_ms": 5, "service_duration_ms": 20,
        "cleanup_duration_ms": 3, "attempted_requests": 1,
        "service_usage": {"input_tokens": None, "output_tokens": None,
                          "input_observed_requests": 0, "output_observed_requests": 0},
        "cache_warmup": {
            "source": "first_turns", "status": "completed", "target_scope": "initial_cycle_0",
            "selected_sessions": 2, "input_count": 2, "planned_requests": 8,
            "attempted_requests": 8, "succeeded_requests": 8, "repeats": 4,
            "concurrency": 2, "request_limit": 100, "covered_inputs": 2,
            "output_policy": "preserve", "dispatch_order": "input_repeat",
            "duration_ms": 60, "formal_start_delay_ms": 12,
            "usage": {"input_tokens": 80, "output_tokens": None,
                      "input_observed_requests": 4, "output_observed_requests": 0},
        },
    }}


def test_warmup_summary_separates_partial_usage_delivery_and_residency():
    metadata = warmup_metadata()
    text = cache_warmup_summary(metadata)
    for expected in ("shared inference endpoint", "repeats 4", "concurrency 2", "preserve output budget",
                     "preparation 100.000 ms", "cache 60.000 ms", "formal start gap 12.000 ms",
                     "input 80 token (partial, 4/8 requests)", "output unknown (0/8 requests)",
                     "inputs delivered 2/2", "actual replica unverified",
                     "backend unverified"):
        assert expected in text
    assert "input 0 token" not in text


def test_warmup_summary_does_not_render_unstructured_fields_or_urls():
    metadata = warmup_metadata()
    warmup = metadata["preparation"]["cache_warmup"]
    warmup.update(failure_reason="PRIVATE body", completed_ns=123456789,
                  actual_route_verification="verified", backend_verification="verified")
    warmup.update(endpoint_fingerprint="PRIVATE", base_url="http://PRIVATE", headers={"secret": "PRIVATE"})
    text = cache_warmup_summary(metadata)
    assert "PRIVATE" not in text and "123456789" not in text
    assert "actual replica unverified" in text and "backend unverified" in text


def test_config_preview_shows_distribution_controls_without_endpoint_urls(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"pipeline": {}, "application": {"preparation": {"cache_warmup": {
        "source": "first_turns", "sessions": 2, "repeats": 3, "concurrency": 2, "request_limit": 100,
    }}}}))
    summary = config_summary(path)
    fields = {row["field"]: row["value"] for row in summary["items"]}
    assert fields["cache_warmup_repeats"] == 3
    assert fields["cache_warmup_concurrency"] == 2
    assert fields["cache_warmup_request_limit"] == 100
    assert "PRIVATE" not in str(summary)


def test_dataset_warmup_summary_and_preview_show_the_separate_output_limit(tmp_path):
    metadata = warmup_metadata()
    metadata["preparation"]["cache_warmup"].update(source="dataset", output_policy="limited", max_output_tokens=1)
    assert "output budget at most 1 tokens" in cache_warmup_summary(metadata)
    assert "输出上限 1 token" in cache_warmup_summary(metadata, chinese=True)
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"pipeline": {}, "application": {"preparation": {"cache_warmup": {
        "source": "dataset", "sessions": 4, "max_tokens": 1, "concurrency": 2,
        "dataset": {"loader": {"settings": {"data_files": "PRIVATE"}}},
    }}}}))
    fields = {row["field"]: row["value"] for row in config_summary(path)["items"]}
    assert fields["cache_warmup_source"] == "dataset"
    assert fields["cache_warmup_max_tokens"] == 1
    assert fields["cache_warmup_sessions"] == 4
    assert "PRIVATE" not in str(fields)
