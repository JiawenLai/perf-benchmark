"""SGLang bench input totals stay dual-sourced instead of an indeterminate count."""

import json
from pathlib import Path

from benchmarks.real_serving_validation_2026_10_28.compare import assess_measurement
from benchmarks.real_serving_validation_2026_10_28.sglang_native import input_token_integrity, normalize

PUBLISHED = {
    "random": {"official": 8160, "usage": 8529, "template": 8192, "output": 2048},
    "gsm8k": {"official": 1180, "usage": 1212, "template": 1212, "output": 2048},
}
COMPARISON = Path("benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md")


def _parts(total: int, count: int = 16) -> list[int]:
    base, extra = divmod(total, count)
    return [base + (1 if index < extra else 0) for index in range(count)]


def _records(loader: list[int], usage: list[int], template: list[int], *, success: bool = True) -> list[dict]:
    return [{
        "output": {"success": success, "prompt_len": used, "output_len": 128},
        "native_initial_prompt_tokens": initial,
        "expected_prompt_tokens": expected,
        "requested_output_tokens": 128,
    } for initial, used, expected in zip(loader, usage, template, strict=True)]


def _native(directory: Path, cohort: dict, completed: int = 16) -> None:
    (directory / "native-result.jsonl").write_text(json.dumps({
        "completed": completed, "duration": 1.0,
        "mean_ttft_ms": 100.0, "mean_e2e_latency_ms": 2000.0, "mean_tpot_ms": 15.0,
        "mean_itl_ms": 15.0, "request_throughput": 0.5, "output_throughput": 60.0,
        "total_input_tokens": cohort["official"], "total_output_tokens": cohort["output"],
    }) + "\n")


def _cohort_records(name: str) -> list[dict]:
    cohort = PUBLISHED[name]
    return _records(_parts(cohort["official"]), _parts(cohort["usage"]), _parts(cohort["template"]))


def test_published_cohorts_keep_official_usage_and_template_apart(tmp_path):
    for name, cohort in PUBLISHED.items():
        directory = tmp_path / name
        directory.mkdir()
        _native(directory, cohort)
        records = _cohort_records(name)
        view = normalize(directory, records)
        integrity = view["metric_integrity"]["input_tokens"]

        assert view["counts"]["input_tokens"] == cohort["official"]
        assert view["counts"]["input_tokens"] != cohort["usage"]
        assert view["input_token_sources"] == {
            "official_native_field": cohort["official"],
            "server_usage": cohort["usage"],
            "closed_thinking_template": cohort["template"],
        }
        assert integrity["status"] == "dual_sourced"
        assert integrity["native_formal_total"] == cohort["official"]
        assert integrity["loader_estimate_total"] == cohort["official"]
        assert integrity["native_request_server_usage_total"] == cohort["usage"]
        assert integrity["exact_closed_thinking_template_total"] == cohort["template"]
        assert {cohort["official"], cohort["usage"], cohort["template"]} <= {
            integrity["native_formal_total"],
            integrity["native_request_server_usage_total"],
            integrity["exact_closed_thinking_template_total"],
        }

        assessed = assess_measurement("sglang", directory, view, 16)
        assert assessed["measurement_status"] == "passed"
        assert assessed["measurement_reasons"] == []
        for metric in ("ttft_ms", "e2e_ms", "tpot_ms", "output_token_throughput"):
            assert view["metrics"][metric]["value"] > 0


def test_equal_sources_match_and_unknown_disagreement_stays_indeterminate(tmp_path):
    matched = input_token_integrity(512, _records([256, 256], [256, 256], [256, 256]))
    assert matched["status"] == "matched"

    directory = tmp_path / "mismatch"
    directory.mkdir()
    cohort = {"official": 100, "usage": 90, "template": 80, "output": 16}
    _native(directory, cohort, completed=2)
    # Official total is not the loader estimate, so this is not the known template split.
    records = _records([40, 40], [50, 40], [30, 50])
    view = normalize(directory, records)
    assert view["counts"]["input_tokens"] == 100
    assert view["metric_integrity"]["input_tokens"]["status"] == "mismatch"
    assert view["metric_integrity"]["input_tokens"]["native_request_server_usage_total"] == 90
    assessed = assess_measurement("sglang", directory, view, 2)
    assert assessed["measurement_status"] == "indeterminate"
    assert any("mismatch" in reason for reason in assessed["measurement_reasons"])


def test_missing_usage_and_collapsed_dual_source_stay_indeterminate(tmp_path):
    failed = _records(_parts(8160), _parts(8529), _parts(8192), success=False)
    missing = input_token_integrity(8160, failed)
    assert missing["status"] == "unavailable"
    assert missing["native_formal_total"] == 8160
    assert missing["native_request_server_usage_total"] is None

    directory = tmp_path / "random"
    directory.mkdir()
    _native(directory, PUBLISHED["random"])
    view = normalize(directory, _cohort_records("random"))
    without_usage = json.loads(json.dumps(view))
    without_usage["metric_integrity"]["input_tokens"]["status"] = "unavailable"
    without_usage["metric_integrity"]["input_tokens"]["native_request_server_usage_total"] = None
    assessed = assess_measurement("sglang", directory, without_usage, 16)
    assert assessed["measurement_status"] == "indeterminate"
    assert any("unavailable" in reason for reason in assessed["measurement_reasons"])

    collapsed = json.loads(json.dumps(view))
    collapsed["counts"]["input_tokens"] = PUBLISHED["random"]["usage"]
    rewritten = assess_measurement("sglang", directory, collapsed, 16)
    assert rewritten["measurement_status"] == "indeterminate"
    assert any("separate totals" in reason for reason in rewritten["measurement_reasons"])
    assert collapsed["metric_integrity"]["input_tokens"]["native_formal_total"] == 8160


def test_partial_server_overwrite_is_not_the_known_split():
    records = _records([510] * 16, [533] * 15 + [510], [512] * 16)
    integrity = input_token_integrity(sum(record["native_initial_prompt_tokens"] for record in records), records)
    assert integrity["status"] == "mismatch"
    assert integrity["native_formal_total"] != integrity["native_request_server_usage_total"]


def test_comparison_groups_are_dual_sourced_without_rewriting_published_totals():
    text = COMPARISON.read_text()
    rows = [line for line in text.splitlines() if line.startswith("| SGLang bench |")]
    assert len(rows) == 8
    assert all(line.endswith("| 双源分列 |") for line in rows)
    assert all("输入计数未定" not in line for line in rows)
    for number in ("8160", "8529", "8192", "1180", "1212"):
        assert number in text
    historical = [
        Path("benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md").read_text(),
        Path("benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md").read_text(),
    ]
    for document in historical:
        assert "8160" in document and "1180" in document
        assert "8529" in document and "1212" in document
