"""RS-3: one AISBench stall is a wait-point label, not a fleet incompatibility."""

from decimal import Decimal
from pathlib import Path

import pytest

from benchmarks.aisbench_stall_wait_point import (
    CARD,
    HISTORICAL_CASE_ID,
    LATER_CASE_IDS,
    build_report,
    classify_reverify,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
CACHE = VALIDATION / "cache_sglang_results.md"
ADAPTER = ROOT / "benchmarks/cross_tool_runners/evalscope_aisbench.py"
COMPARE = VALIDATION / "compare.py"


@pytest.fixture(scope="module")
def report():
    return build_report()


def test_published_case_keeps_partial_facts_and_an_unproven_cause(report):
    case = report["published_case"]
    assert case["case_id"] == HISTORICAL_CASE_ID == "r01-random-c1-aisbench"
    assert case["engine"] == "SGLang"
    assert case["workload"] == "random"
    assert case["concurrency"] == "C1"
    assert case["repetition"] == "R1"
    assert case["tool"] == "AISBench"
    assert case["native_success_partial"] == 11
    assert case["post"] == 12
    assert case["recv"] == 11
    assert case["cancel_elapsed_s"] == "659.75"
    assert case["cancel_elapsed_phrase"] == "约 660 秒"
    assert case["final_report"] is False
    assert case["filled_to_16"] is False
    assert case["failure_count_filled"] is False
    assert case["latency_filled"] is False
    assert case["cause"] == "unproven"
    assert case["wait_point"] == "unlocalized"
    assert case["symptom_call_site"] == "unobserved"
    assert case["verdict"] == "documented_single_case"
    assert case["general_incompatibility"] is False
    assert report["clear"] == "wait_point"
    assert report["card"] == CARD
    assert report["cause"] == "unproven"
    assert report["fleet_ranking"] is False
    assert report["formula_changed"] is False
    assert report["history_rewritten"] is False
    assert report["card_failed"] is False
    assert report["history"]["sources_match_published_case"] is True
    assert report["history"]["missing_anchors"] == []
    assert "普遍不兼容" not in case["verdict"]
    assert report["prohibition"] == "不能据一次案例判定普遍不兼容"


def test_harness_bounds_do_not_become_the_published_cause(report):
    adapter = report["wait_points"]["adapter_subprocess_timeout"]
    matrix = report["wait_points"]["matrix_process_group_wait"]
    assert adapter["default_seconds"] == 240
    assert adapter["published_case"] == "not_recorded_as_fired"
    assert adapter["default_timer_fired"] is False
    assert adapter["proves_cause"] is False
    assert matrix["default_wait_seconds"] == 1860
    assert matrix["published_case"] == "process_group_cancel_recorded_timer_unobserved"
    assert matrix["default_timer_fired"] is False
    assert matrix["proves_cause"] is False
    assert Decimal(report["published_case"]["cancel_elapsed_s"]) < Decimal(1860)
    assert report["published_case"]["cancel_elapsed_s"] != "240"
    assert "default=240" in ADAPTER.read_text(encoding="utf-8")
    compare = COMPARE.read_text(encoding="utf-8")
    assert "default=1800" in compare
    assert "timeout=args.timeout + 60" in compare
    assert "start_new_session=True" in compare
    assert report["wait_points"]["debug_monitor_exit"]["kind"] == "ruled_out"
    assert report["wait_points"]["debug_monitor_exit"]["proves_cause"] is False
    assert report["wait_points"]["request_level_timeout"]["present"] is False
    assert report["wait_points"]["native_tcp_after_decode"]["call_site"] == "unobserved"
    assert report["wait_points"]["final_summary_absent"]["proves_cause"] is False
    assert all(point["proves_cause"] is False for point in report["wait_points"].values())


def test_later_groups_are_contrast_and_do_not_close_the_case(report):
    later = report["later_groups"]
    assert later["role"] == "contrast_only"
    assert later["count"] == 7
    assert tuple(later["case_ids"]) == LATER_CASE_IDS
    assert later["closes_card"] is False
    assert later["proves_general_compatibility"] is False
    assert later["proves_general_incompatibility"] is False
    assert report["vllm_aisbench_contrast"]["role"] == "contrast_only"
    assert report["vllm_aisbench_contrast"]["closes_card"] is False
    assert report["not_closed_by"] == ["RS-1", "RS-2", "#97"]


def test_not_reproduced_is_soft_ok_and_does_not_invent_timing():
    result = classify_reverify({"run_id": "rs3-reverify-1", "final_report": True})
    assert result["verdict"] == "not_reproduced"
    assert result["stall_reproduced"] is False
    assert result["soft_ok"] is True
    assert result["card_failed"] is False
    assert result["elapsed_s"] is None
    assert result["general_incompatibility"] is False
    assert result["cause"] == "unproven"
    assert result["history_rewritten"] is False


def test_same_pattern_on_a_new_run_stays_one_case():
    result = classify_reverify({
        "run_id": "rs3-reverify-2",
        "final_report": False,
        "native_success_partial": 11,
        "post": 12,
        "recv": 11,
        "elapsed_s": "120",
        "elapsed_measured": True,
    })
    assert result["verdict"] == "same_pattern_new_run"
    assert result["stall_reproduced"] is True
    assert result["cause"] == "unproven"
    assert result["wait_point"] == "unlocalized"
    assert result["general_incompatibility"] is False
    assert result["card_failed"] is False
    assert result["counts"] == {"native_success_partial": 11, "post": 12, "recv": 11}
    assert result["elapsed_s"] == "120"


def test_different_counts_are_not_rewritten_to_the_published_case():
    result = classify_reverify({
        "run_id": "rs3-reverify-8",
        "final_report": False,
        "native_success_partial": 15,
        "post": 16,
        "recv": 15,
    })
    assert result["verdict"] == "different_incomplete_case"
    assert result["stall_reproduced"] is None
    assert result["counts"] == {"native_success_partial": 15, "post": 16, "recv": 15}
    assert result["cause"] == "unproven"
    assert result["general_incompatibility"] is False
    assert result["card_failed"] is False


def test_incomplete_observation_does_not_fill_the_published_counts():
    result = classify_reverify({"run_id": "rs3-reverify-3", "final_report": False})
    assert result["verdict"] == "observation_incomplete"
    assert result["counts_filled"] is False
    assert result["stall_reproduced"] is None
    assert result["soft_ok"] is True
    assert result["card_failed"] is False
    assert "native_success_partial" not in result


def test_published_ids_unmeasured_elapsed_and_invented_causes_are_rejected():
    assert classify_reverify({
        "run_id": HISTORICAL_CASE_ID, "final_report": True,
    })["reason"] == "new_run_id_required"
    assert classify_reverify({
        "run_id": "r02-random-c1-aisbench", "final_report": True,
    })["reason"] == "new_run_id_required"
    assert classify_reverify({
        "run_id": "rs3-reverify-4", "final_report": True, "elapsed_s": "659.75",
    })["reason"] == "elapsed_not_measured"
    assert classify_reverify({
        "run_id": "rs3-reverify-4",
        "final_report": True,
        "elapsed_s": 659.75,
        "elapsed_measured": True,
    })["reason"] == "elapsed_not_exact"
    assert classify_reverify({
        "run_id": "rs3-reverify-4",
        "final_report": False,
        "cause": "tcp_deadlock",
    })["reason"] == "cause_not_established"


def test_fleet_claim_is_refused_and_closed_cards_do_not_close_this_one():
    fleet = classify_reverify({
        "run_id": "rs3-reverify-5",
        "final_report": True,
        "conclusion": "普遍不兼容",
    })
    assert fleet["verdict"] == "rejected"
    assert fleet["reason"] == "fleet_claim_refused"
    assert fleet["general_incompatibility"] is False
    assert fleet["card_failed"] is False
    flagged = classify_reverify({
        "run_id": "rs3-reverify-5",
        "final_report": True,
        "general_incompatibility": True,
    })
    assert flagged["reason"] == "fleet_claim_refused"
    ignored = classify_reverify({
        "run_id": "rs3-reverify-6",
        "final_report": True,
        "closed_cards": ["RS-1", "RS-2", "#97"],
    })
    assert ignored["verdict"] == "not_reproduced"
    assert ignored["closed_cards_ignored"] == ["RS-1", "RS-2", "#97"]
    assert ignored["not_closed_by"] == ["RS-1", "RS-2", "#97"]


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_is_offline_soft_ok_and_service_up_runs_nothing():
    down = build_report(base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"] == {
        "mode": "offline",
        "reason": "service_down",
        "endpoint": "http://127.0.0.1:30000",
        "soft_ok": True,
        "clear": "wait_point",
        "new_run_id": None,
        "stall_reproduced": None,
        "elapsed_s": None,
        "card_failed": False,
        "general_incompatibility": False,
        "live_result": False,
    }
    assert down["reverify"] is None
    assert down["card_failed"] is False
    up = build_report(base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["reason"] == "live_reverify_not_executed"
    assert up["service"]["stall_reproduced"] is None
    assert up["service"]["elapsed_s"] is None
    assert up["service"]["soft_ok"] is True
    assert up["service"]["card_failed"] is False
    idle = build_report()
    assert idle["service"]["mode"] == "offline"
    assert idle["service"]["reason"] == "no_service_requested"


def test_a_rejected_reverify_does_not_replace_the_published_case():
    report = build_report(reverify={
        "run_id": "rs3-reverify-7",
        "final_report": True,
        "general_incompatibility": True,
    })
    assert report["reverify"]["verdict"] == "rejected"
    assert report["reverify_accepted"] is False
    assert report["published_case"]["verdict"] == "documented_single_case"
    assert report["published_case"]["native_success_partial"] == 11
    assert report["card_failed"] is False
    assert report["general_incompatibility"] is False


def test_historical_usage_cache_and_protocol_text_stay_put():
    comparison = COMPARISON.read_text(encoding="utf-8")
    results = RESULTS.read_text(encoding="utf-8")
    for literal in ("8529", "8192", "8160", "1180", "1212"):
        assert literal in comparison
    assert "不互相改写" in comparison
    assert "不能说 43/43 全通过" in comparison
    assert "仍严格 ProtocolError" in comparison
    cache = CACHE.read_text(encoding="utf-8")
    assert "[?,?,?,?]" in cache
    assert "问号表示服务未报告，绝不是零。" in cache
    assert "indeterminate" in results
    assert "不补成 16 条，也不填零" in results


def test_report_cites_the_locked_sources_and_stays_outside_core(report):
    citations = report["citations"]
    assert citations["tip"] == "da0e3f72b77d1f03179a37a02fe354baee0aa446"
    assert citations["wave"] == "Wave-2 Eng order 2nd"
    assert citations["notion"].endswith("40891aaf20ca810db042d8de489cd02e")
    assert citations["lock"].endswith("ac-lock-2026-10-29-rs3-aisbench-stall.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["results"].endswith("RESULTS.md")
    assert len(citations["gather"]) == 3
    assert report["out_of_scope"][:6] == [
        "homepage", "dig", "#91", "RS-6", "RS-2", "embedding/rerank",
    ]
    module = ROOT / "benchmarks/aisbench_stall_wait_point.py"
    assert "perf_benchmark" not in module.parts
    assert "import perf_benchmark" not in module.read_text(encoding="utf-8")
