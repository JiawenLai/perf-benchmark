"""RS-1 provenance: published TTFT means are not a shared-clock ranking."""

from decimal import Decimal
from pathlib import Path

import pytest

from benchmarks.ttft_cross_tool_provenance import (
    CARD,
    DEFINITIONS,
    build_report,
    classify_same_request,
    segment_send_to_first_output,
)


ROOT = Path(__file__).resolve().parents[2]
COMPARISON = ROOT / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
CACHE = ROOT / "benchmarks/real_serving_validation_2026_10_28/cache_sglang_results.md"
RESULTS = ROOT / "benchmarks/real_serving_validation_2026_10_28/RESULTS.md"


@pytest.fixture(scope="module")
def report():
    return build_report(COMPARISON.read_text(encoding="utf-8"))


def _c4(report, engine, section, repetition):
    matches = [pair for pair in report["c4_vllm_bench"]
               if pair["engine"] == engine and pair["section"] == section
               and pair["repetition"] == repetition]
    assert len(matches) == 1
    return matches[0]


def test_published_c4_vllm_bench_is_a_provenance_warning_not_a_ranking(report):
    pair = _c4(report, "SGLang", "GSM8K 原始问题 并发4", "R1")
    assert pair["published_our_ttft_ms"] == "156.392"
    assert pair["published_peer_ttft_ms"] == "72.765"
    assert pair["published_our_tpot_ms"] == "16.547"
    assert pair["published_peer_tpot_ms"] == "16.454"
    assert pair["verdict"] == "non_comparable"
    assert pair["reason"] == "separate_runs_no_shared_request_clock"
    assert pair["clock"] == "separate_process"
    assert pair["first_output"] == "unmapped"
    assert pair["segment"] == "unobserved"
    assert pair["our_trial_ttft_ms"] is None
    assert pair["residual"]["peer_minus_ours_ms"] == "-83.627"
    assert pair["residual"]["status"] == "warn"
    assert pair["residual"]["measured_segment"] is False
    assert pair["residual"]["engine_ranking"] is False
    assert pair["tpot"]["absolute_delta_ms"] == "0.093"
    assert pair["tpot"]["proves_first_output_alignment"] is False
    assert report["clear"] == "provenance"
    assert report["engine_ranking"] is False
    assert report["formula_changed"] is False
    assert report["card"] == CARD
    assert report["not_closed_by"] == ["RS-5", "RS-8"]


def test_every_c4_vllm_bench_mean_stays_lower_and_non_comparable(report):
    assert len(report["c4_vllm_bench"]) == 8
    for pair in report["c4_vllm_bench"]:
        assert pair["verdict"] == "non_comparable"
        assert pair["our_trial_ttft_ms"] is None
        assert Decimal(pair["published_peer_ttft_ms"]) < Decimal(pair["published_our_ttft_ms"])
        assert pair["tpot"]["proves_first_output_alignment"] is False
        assert pair["published_our_ttft_ms"] in COMPARISON.read_text(encoding="utf-8")
        assert pair["published_peer_ttft_ms"] in COMPARISON.read_text(encoding="utf-8")


def test_missing_published_ttft_is_not_filled(report):
    absent = [pair for pair in report["published_pairs"] if pair["verdict"] == "published_value_absent"]
    assert len(absent) == 1
    pair = absent[0]
    assert pair["peer_tool"] == "AISBench"
    assert pair["repetition"] == "R1"
    assert pair["published_peer_ttft_ms"] is None
    assert pair["our_trial_ttft_ms"] is None
    assert pair["residual"] is None


def test_historical_usage_and_cache_marks_are_not_rewritten():
    text = COMPARISON.read_text(encoding="utf-8")
    for literal in ("8529", "8192", "8160", "1180", "1212"):
        assert literal in text
    assert "不互相改写" in text
    cache = CACHE.read_text(encoding="utf-8")
    assert "[?,?,?,?]" in cache
    assert "问号表示服务未报告，绝不是零。" in cache
    assert "indeterminate" in RESULTS.read_text(encoding="utf-8")


def test_definitions_keep_first_output_predicates_distinct():
    assert DEFINITIONS["perf-benchmark"]["counts_role_only"] is False
    assert DEFINITIONS["vllm"]["published_matrix_variant"] == "unmapped"
    assert DEFINITIONS["vllm"]["counts_role_only"] == "depends_on_unmapped_variant"
    assert DEFINITIONS["aisbench"]["counts_usage_only"] is True
    assert DEFINITIONS["sglang"]["counts_role_only"] is False
    assert DEFINITIONS["perf-benchmark"]["first_output"] != DEFINITIONS["vllm"]["first_output_variants"]["pre_62341_and_vllm_0_32_0"]


def test_close_tpot_on_separate_clocks_does_not_prove_first_output():
    result = classify_same_request({
        "clock": "separate_process",
        "first_output": "same_predicate",
        "our_tpot_ms": "16.500",
        "peer_tpot_ms": "16.500",
        "peer_ttft_ms": "70.194",
        "closed_cards": ["RS-8", "RS-5"],
    })
    assert result["verdict"] == "non_comparable"
    assert result["our_trial_ttft_ms"] is None
    assert result["peer_native_ttft_ms"] == "70.194"
    assert result["tpot_proves_first_output_alignment"] is False
    assert result["closed_cards_ignored"] == ["RS-8", "RS-5"]
    assert result["clear"] == "provenance"


def test_shared_clock_segments_sum_and_residual_warns_without_a_formula_change():
    result = classify_same_request({
        "request_id": "req-1",
        "clock": "shared_monotonic",
        "first_output": "same_predicate",
        "order": ("send", "role_frame", "first_output"),
        "stamps": {"send": 1_000, "role_frame": 1_400, "first_output": 1_900},
        "peer_stamps": {"send": 1_000, "role_frame": 1_200, "first_output": 1_500},
        "peer_ttft_ms": "0.0005",
    })
    assert result["verdict"] == "mapped_residual"
    assert result["status"] == "warn"
    assert result["formula_changed"] is False
    assert result["engine_ranking"] is False
    assert result["segment"]["send_to_first_output_ns"] == 900
    assert sum(part["ns"] for part in result["segment"]["parts"]) == 900
    assert result["residual_ns"] == 400
    assert result["our_trial_ttft_ms"] == "0.0009"
    assert result["peer_native_ttft_ms"] == "0.0005"


def test_different_predicate_does_not_subtract_clocks():
    result = classify_same_request({
        "request_id": "req-2",
        "clock": "shared_monotonic",
        "first_output": "different_predicate",
        "stamps": {"send": 10, "first_output": 30},
        "peer_stamps": {"send": 10, "first_output": 20},
        "peer_ttft_ms": "0.00001",
    })
    assert result["verdict"] == "semantics_unmapped"
    assert result["segment"] == "unobserved"
    assert result["our_trial_ttft_ms"] is None
    assert "residual_ns" not in result


def test_missing_middle_is_unobserved_and_not_zero_filled():
    span = segment_send_to_first_output(
        {"send": 10, "role_frame": None, "first_output": 40},
        ("send", "role_frame", "first_output"),
    )
    assert span["status"] == "observed"
    assert span["send_to_first_output_ns"] == 30
    assert span["decomposition"] == "unobserved"
    assert span["parts"] is None
    assert 0 not in span["missing"]


def test_absent_end_clock_does_not_invent_a_span():
    span = segment_send_to_first_output({"send": 10, "first_output": None})
    assert span["status"] == "unobserved"
    assert "send_to_first_output_ns" not in span


@pytest.mark.parametrize("bad,reason", [(5, "reversed_timing"), (50, "reversed_timing"),
                                       (1.5, "clock_not_integer_ns"), (True, "clock_not_integer_ns")])
@pytest.mark.parametrize("missing", ["middle", "first_output"])
def test_missing_clock_does_not_hide_invalid_observed_clock(bad, reason, missing):
    stamps = {"send": 10, "bad": bad, "middle": 30, "first_output": 40}
    stamps[missing] = None
    result = classify_same_request({
        "request_id": "invalid-clock", "clock": "shared_monotonic",
        "first_output": "same_predicate", "stamps": stamps,
        "order": ("send", "bad", "middle", "first_output"),
    })
    assert result["verdict"] == "rejected"
    assert result["reason"] == reason
    assert result["our_trial_ttft_ms"] is None


def test_reversed_or_non_integer_clocks_are_rejected():
    assert segment_send_to_first_output({"send": 20, "first_output": 10})["reason"] == "reversed_timing"
    assert segment_send_to_first_output({"send": 1.5, "first_output": 2})["reason"] == "clock_not_integer_ns"
    assert segment_send_to_first_output({"send": True, "first_output": 2})["reason"] == "clock_not_integer_ns"


def test_peer_declaration_cannot_override_stamps():
    result = classify_same_request({
        "request_id": "req-3",
        "clock": "shared_monotonic",
        "first_output": "same_predicate",
        "stamps": {"send": 0, "first_output": 2_000_000},
        "peer_stamps": {"send": 0, "first_output": 1_000_000},
        "peer_ttft_ms": "70.194",
    })
    assert result["verdict"] == "rejected"
    assert result["reason"] == "peer_ttft_disagrees_with_stamps"
    assert result["our_trial_ttft_ms"] == "2"


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_is_offline_soft_ok_and_service_up_measures_nothing():
    text = COMPARISON.read_text(encoding="utf-8")
    down = build_report(text, base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"] == {
        "mode": "offline", "soft_ok": True, "clear": "provenance", "reason": "service_down",
        "endpoint": "http://127.0.0.1:30000", "new_run_id": None, "measured_ttft_ms": None,
    }
    up = build_report(text, base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["measured_ttft_ms"] is None
    assert up["service"]["new_run_id"] is None
    assert up["service"]["reason"] == "scoped_c4_not_executed"


def test_report_cites_the_locked_sources(report):
    citations = report["citations"]
    assert citations["tip"] == "66ad6fa01e5378553bfb7492b08beba7beebaa4d"
    assert citations["notion"].endswith("40891aaf20ca8119a2d2defcf2010918")
    assert citations["lock"].endswith("ac-lock-2026-10-29-rs1-ttft-cross-tool.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["results"].endswith("RESULTS.md")
    assert len(citations["gather"]) == 3
