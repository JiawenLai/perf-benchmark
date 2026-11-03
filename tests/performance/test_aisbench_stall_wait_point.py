"""RS-3 wait-point label, and the separate W3-5 Formal remasure claim."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from benchmarks.aisbench_stall_wait_point import (
    CARD,
    CLEAR_DOES_NOT_MEAN,
    FORMAL_CLEAR,
    FORMAL_ENV_ARM,
    FORMAL_ENV_CARD,
    FORMAL_ENV_CLEAR,
    FORMAL_INEQUALITIES,
    FORMAL_LOCK_SHA256,
    FORMAL_TIP,
    FORMAL_TIP_SHA,
    HISTORICAL_CASE_ID,
    LATER_CASE_IDS,
    PREFERRED_IMAGE,
    SOT_IMAGES,
    assess_formal_wait_point,
    build_formal_report,
    build_report,
    classify_reverify,
    main,
)
from benchmarks.cross_tool_runners.evalscope_aisbench import (
    FORMAL_CLEAR as ADAPTER_CLEAR,
    FORMAL_ENV_ARM as ADAPTER_ARM,
    FORMAL_ENV_CARD as ADAPTER_CARD,
    FORMAL_ENV_CLEAR as ADAPTER_CLEAR_ENV,
    attach_formal_stamp,
    formal_wait_point_hook,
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


def _live_capture(**overrides):
    capture = {
        "source": "live",
        "run_id": "run-w3-aisbench-stall-001",
        "image": PREFERRED_IMAGE,
        "host": "windows_docker",
        "engine": "sglang",
        "final_report": False,
        "native_success_partial": 11,
        "post": 12,
        "recv": 11,
        "stall_site": "operator_cancel_boundary",
    }
    capture.update(overrides)
    return capture


def test_formal_default_does_not_launch_or_rewrite_the_published_case():
    report = build_formal_report(None)
    assert report["clear"] == FORMAL_CLEAR
    assert report["card"] == "W3-5"
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["formal_done"] is False
    assert report["live_remeasure_recorded"] is False
    assert report["run_id"] is None
    assert report["acceptance"] == "not_yet_accepted"
    assert report["cause"] == "unproven"
    assert report["wait_point"] == "unlocalized"
    assert report["proves_cause"] is False
    assert report["general_incompatibility"] is False
    assert report["history_rewritten"] is False
    assert report["filled_to_16"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["soft_ok_is_formal"] is False
    assert report["rs3_soft_ok_redone"] is False
    assert report["dig_hold"] is True
    assert report["w3_4_reopened"] is False
    assert report["w3_6_locked"] is False
    assert report["w3_7_locked"] is False
    assert report["tip"] == FORMAL_TIP == "699f8660"
    assert report["tip_sha"] == FORMAL_TIP_SHA
    assert report["lock_sha256"] == FORMAL_LOCK_SHA256
    assert report["lock"].endswith("ac-lock-2026-11-03-w3-5-aisbench-stall-waitpoint-live.md")
    assert report["notion"].endswith("40991aaf20ca81c38982e13409062d94")
    assert tuple(report["inequalities"]) == FORMAL_INEQUALITIES
    assert "普遍不兼容" in report["clear_does_not_mean"]
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    historical = report["historical_case"]
    assert historical["native_success_partial"] == 11
    assert historical["post"] == 12
    assert historical["recv"] == 11
    assert historical["cancel_elapsed_s"] == "659.75"
    assert historical["cancel_elapsed_phrase"] == "约 660 秒"
    assert historical["final_report"] is False
    assert historical["rewritten"] is False
    assert historical["role"] == "published_history_not_this_remeasure"
    assert historical["clear"] == "wait_point"
    assert report["later_groups"]["role"] == "contrast_only"
    assert report["later_groups"]["closes_card"] is False
    assert report["history"]["sources_match_published_case"] is True
    assert report["citations"]["open_row"] == "AISBench 一次停滞"
    assert report["citations"]["matrix_note"] == "R1 取消、无终报；R2 通过"
    assert report["citations"]["rs3_role"] == "prior_soft_ok_history_only"
    assert report["citations"]["results_note"] == "不能据此归因为整个平台不可用"
    assert report["preferred_image"] == PREFERRED_IMAGE
    assert report["preferred_image"].endswith("lmsysorg/sglang:latest")
    assert report["preferred_family"] == "sglang"
    assert report["image_order"] == list(SOT_IMAGES)
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["kind"] == "windows_docker"
    assert report["required_host"]["provider"] == "xuanyuan"
    assert report["required_host"]["formal_done"] is False
    assert "service" not in report
    assert report["native_success_partial"] is None
    assert report["post"] is None
    assert report["recv"] is None


def test_live_same_pattern_records_a_site_without_closing_formal_or_history():
    report = build_formal_report(_live_capture(elapsed_s="120", elapsed_measured=True))
    assert report["outcome"] == "live_same_pattern"
    assert report["live_remeasure_recorded"] is True
    assert report["formal_done"] is False
    assert report["acceptance"] == "not_yet_accepted"
    assert report["run_id"] == "run-w3-aisbench-stall-001"
    assert report["stall_reproduced"] is True
    assert report["stall_site"] == "operator_cancel_boundary"
    assert report["wait_point"] == "operator_cancel_boundary"
    assert report["proves_cause"] is False
    assert report["cause"] == "unproven"
    assert report["counts"] == {"native_success_partial": 11, "post": 12, "recv": 11}
    assert report["elapsed_s"] == "120"
    assert report["counts_filled"] is False
    assert report["filled_to_16"] is False
    assert report["history_rewritten"] is False
    assert report["general_incompatibility"] is False
    assert report["historical_case"]["native_success_partial"] == 11
    assert report["historical_case"]["cancel_elapsed_s"] == "659.75"
    assert report["historical_case"]["final_report"] is False
    assert report["historical_case"]["rewritten"] is False
    assert report["required_host"]["executed"] is True
    assert report["required_host"]["formal_done"] is False
    assert report["image"] == PREFERRED_IMAGE
    assert report["engine"] == "sglang"


def test_live_final_report_is_not_reproduced_and_does_not_name_a_stall():
    report = build_formal_report(_live_capture(
        final_report=True,
        stall_site="unlocalized",
        native_success_partial=16,
        post=16,
        recv=16,
        outcome="live_same_pattern",
    ))
    assert report["outcome"] == "not_reproduced"
    assert report["stall_reproduced"] is False
    assert report["formal_done"] is False
    assert report["live_remeasure_recorded"] is True
    assert report["final_report"] is True
    assert report["counts"] is None
    assert report["native_success_partial"] is None
    assert report["historical_case"]["native_success_partial"] == 11
    assert report["historical_case"]["final_report"] is False
    assert report["cause"] == "unproven"
    conflict = assess_formal_wait_point(_live_capture(
        final_report=True, stall_site="server_recv_gap",
    ))
    assert conflict["reason"] == "stall_site_conflicts_with_final_report"
    assert conflict["live_remeasure_recorded"] is False
    assert conflict["run_id"] is None


def test_incomplete_live_counts_are_not_filled_from_the_published_case():
    missing = build_formal_report(_live_capture(
        native_success_partial=None, post=None, recv=None, stall_site="unlocalized",
    ))
    assert missing["outcome"] == "honest_residual"
    assert missing["counts"] is None
    assert missing["counts_filled"] is False
    assert missing["native_success_partial"] is None
    assert missing["post"] is None
    assert missing["recv"] is None
    assert missing["stall_reproduced"] is None
    assert missing["cause"] == "unproven"
    assert missing["live_remeasure_recorded"] is True
    assert missing["formal_done"] is False
    assert missing["historical_case"]["post"] == 12
    partial = assess_formal_wait_point(_live_capture(post=None))
    assert partial["outcome"] == "honest_residual"
    assert partial["counts"] is None
    assert partial["post"] is None
    different = build_formal_report(_live_capture(
        native_success_partial=15, post=16, recv=15, stall_site="client_wait",
    ))
    assert different["outcome"] == "different_incomplete_case"
    assert different["counts"] == {"native_success_partial": 15, "post": 16, "recv": 15}
    assert different["stall_reproduced"] is None
    assert different["historical_case"]["native_success_partial"] == 11
    assert different["proves_cause"] is False


def test_rs3_reuse_fleet_cause_and_history_rewrite_are_refused():
    rs3 = assess_formal_wait_point(_live_capture(source="rs3_soft_ok"))
    assert rs3["reason"] == "rs3_soft_ok_is_not_formal_remeasure"
    assert rs3["rs3_soft_ok_redone"] is False
    assert rs3["live_remeasure_recorded"] is False
    assert rs3["formal_done"] is False
    pr105 = assess_formal_wait_point({"claim_basis": "#105", "run_id": "run-w3-reused"})
    assert pr105["reason"] == "rs3_soft_ok_is_not_formal_remeasure"
    assert pr105["pr105_redone"] is False
    fleet = assess_formal_wait_point(_live_capture(conclusion="普遍不兼容"))
    assert fleet["reason"] == "fleet_claim_refused"
    assert fleet["general_incompatibility"] is False
    cause = assess_formal_wait_point(_live_capture(cause="tcp_deadlock"))
    assert cause["reason"] == "invented_root_cause"
    assert cause["invented_root_cause"] is False
    assert cause["cause"] == "unproven"
    proved = assess_formal_wait_point(_live_capture(proves_cause=True))
    assert proved["reason"] == "invented_root_cause"
    assert proved["proves_cause"] is False
    done = assess_formal_wait_point(_live_capture(formal_done=True))
    assert done["reason"] == "formal_done_refused"
    assert done["formal_done"] is False
    assert done["run_id"] is None
    rewritten = assess_formal_wait_point({"filled_to_16": True, "native_success_partial": 16})
    assert rewritten["reason"] == "history_stays"
    assert rewritten["history_rewritten"] is False
    assert rewritten["filled_to_16"] is False
    assert rewritten["native_success_partial"] is None
    elapsed = assess_formal_wait_point({"cancel_elapsed_s": "240"})
    assert elapsed["reason"] == "history_stays"
    assert assess_formal_wait_point({"source": "w3-6"})["reason"] == "out_of_scope"
    assert assess_formal_wait_point({"source": "w3-4"})["reason"] == "out_of_scope"
    assert assess_formal_wait_point({"source": "dig"})["reason"] == "out_of_scope"


def test_soft_ok_paths_do_not_close_formal_or_invent_a_run():
    blocked = assess_formal_wait_point({
        "soft_ok": "blocked_on_host",
        "eng_accepts_soft_ok_formal": True,
        "run_id": "run-w3-should-not-stick",
        "source": "live",
        "native_success_partial": 11,
        "post": 12,
        "recv": 11,
    })
    assert blocked["outcome"] == "blocked_on_host"
    assert blocked["formal_done"] is False
    assert blocked["soft_ok_closes_formal"] is False
    assert blocked["blocked_on_host_closes_formal"] is False
    assert blocked["eng_accepts_soft_ok_formal"] is True
    assert blocked["live_remeasure_recorded"] is False
    assert blocked["run_id"] is None
    assert blocked["native_success_partial"] is None
    bare = assess_formal_wait_point({"soft_ok": "host_unavailable"})
    assert bare["reason"] == "host_unavailable_requires_probe"
    probed = assess_formal_wait_point({
        "soft_ok": "host_unavailable",
        "probed_at": "2026-11-03T03:40:00+08:00",
        "target": "windows-docker",
        "probe_result": "connection refused",
    })
    assert probed["outcome"] == "host_unavailable"
    assert probed["probe"]["target"] == "windows-docker"
    assert probed["run_id"] is None
    assert probed["formal_done"] is False
    assert probed["live_remeasure_recorded"] is False
    no_host = assess_formal_wait_point({
        "soft_ok": "no_host_requested",
        "outcome": "host_unavailable",
        "probed_at": "2026-11-03T03:40:00+08:00",
        "target": "windows-docker",
        "probe_result": "connection refused",
    })
    assert no_host["outcome"] == "no_host_requested"
    assert no_host["outcome"] != "host_unavailable"
    assert "probe" not in no_host
    assert no_host["no_host_requested_is_formal"] is False
    assert no_host["no_host_requested_is_host_unavailable"] is False
    offline = assess_formal_wait_point({"soft_ok": "not_reproduced", "run_id": "run-w3-offline"})
    assert offline["reason"] == "not_reproduced_requires_live_provenance"
    assert offline["run_id"] is None
    assert offline["live_remeasure_recorded"] is False
    down = assess_formal_wait_point({"soft_ok": "service_down"})
    assert down["outcome"] == "service_down"
    assert down["run_id"] is None
    assert down["formal_done"] is False


def test_live_provenance_run_id_image_and_elapsed_are_checked():
    assert assess_formal_wait_point(
        _live_capture(run_id=HISTORICAL_CASE_ID)
    )["reason"] == "new_formal_run_id_required"
    assert assess_formal_wait_point(
        _live_capture(run_id="r02-random-c1-aisbench")
    )["reason"] == "new_formal_run_id_required"
    assert assess_formal_wait_point(
        _live_capture(run_id="run-rs3-again")
    )["reason"] == "new_formal_run_id_required"
    named = assess_formal_wait_point(_live_capture(
        run_id="run-eng-aisbench-stall",
        eng_named_run_id=True,
        image=SOT_IMAGES[1],
        engine="vllm",
    ))
    assert named["live_remeasure_recorded"] is True
    assert named["run_id"] == "run-eng-aisbench-stall"
    assert named["image"] == SOT_IMAGES[1]
    assert named["engine"] == "vllm"
    assert named["formal_done"] is False
    recorded = build_formal_report(_live_capture(
        run_id="run-eng-aisbench-stall",
        eng_named_run_id=True,
        image=SOT_IMAGES[1],
        engine="vllm",
    ))
    assert recorded["preferred_image"] == PREFERRED_IMAGE
    assert recorded["image"] == SOT_IMAGES[1]
    assert recorded["live_remeasure_recorded"] is True
    assert recorded["historical_case"]["post"] == 12
    unnamed = assess_formal_wait_point(_live_capture(run_id="run-eng-aisbench-stall"))
    assert unnamed["reason"] == "new_formal_run_id_required"
    assert assess_formal_wait_point(
        _live_capture(image="lmsysorg/sglang:latest")
    )["reason"] == "image_not_sot"
    assert assess_formal_wait_point(
        _live_capture(host="linux_ci")
    )["reason"] == "host_provenance_missing"
    assert assess_formal_wait_point(
        _live_capture(elapsed_s="659.75")
    )["reason"] == "elapsed_not_measured"
    assert assess_formal_wait_point(
        _live_capture(elapsed_s=659.75, elapsed_measured=True)
    )["reason"] == "elapsed_not_exact"
    assert assess_formal_wait_point(
        _live_capture(stall_site="tcp_deadlock")
    )["reason"] == "stall_site_not_an_observation"
    assert assess_formal_wait_point(
        _live_capture(native_success_partial=True)
    )["reason"] == "counts_not_exact"
    host = assess_formal_wait_point(_live_capture(host={"kind": "windows_docker"}))
    assert host["host"] == "windows_docker"
    assert host["live_remeasure_recorded"] is True


def test_formal_cli_writes_a_claim_and_refuses_published_paths(tmp_path, capsys):
    main(["--formal"])
    printed = json.loads(capsys.readouterr().out)
    assert printed["outcome"] == "live_contrast_not_executed"
    assert printed["formal_done"] is False
    assert printed["run_id"] is None
    assert printed["historical_case"]["recv"] == 11
    capture = tmp_path / "capture.json"
    capture.write_text(json.dumps(_live_capture()), encoding="utf-8")
    output = tmp_path / "nested" / "formal-wait-point.json"
    main(["--formal", "--capture", str(capture), "--output", str(output)])
    stored = json.loads(output.read_text(encoding="utf-8"))
    summary = json.loads(capsys.readouterr().out)
    assert stored["outcome"] == "live_same_pattern"
    assert stored["formal_done"] is False
    assert summary["run_id"] == "run-w3-aisbench-stall-001"
    assert summary["history_rewritten"] is False
    with pytest.raises(SystemExit, match="2026-10-28"):
        main(["--formal", "--output", str(VALIDATION / "formal-wait-point.json")])
    with pytest.raises(SystemExit, match="researchy"):
        main(["--formal", "--output", str(ROOT / "researchy" / "formal-wait-point.json")])
    with pytest.raises(SystemExit, match="does not probe"):
        main(["--formal", "--base-url", "http://127.0.0.1:30000"])


def test_default_cli_stays_on_the_rs3_label(capsys):
    main([])
    report = json.loads(capsys.readouterr().out)
    assert report["clear"] == "wait_point"
    assert report["card"] == CARD
    assert report["published_case"]["native_success_partial"] == 11
    assert report["published_case"]["post"] == 12
    assert report["published_case"]["recv"] == 11


def test_adapter_stamp_does_not_launch_or_change_the_timeout_default():
    assert formal_wait_point_hook({}) is None
    assert ADAPTER_ARM == FORMAL_ENV_ARM
    assert ADAPTER_CARD == FORMAL_ENV_CARD
    assert ADAPTER_CLEAR_ENV == FORMAL_ENV_CLEAR
    assert ADAPTER_CLEAR == FORMAL_CLEAR
    untouched = {"tool": "aisbench", "native_process_timeout_s": 240}
    attach_formal_stamp(untouched, {})
    assert "formal_wait_point" not in untouched
    assert untouched["native_process_timeout_s"] == 240
    stamped = attach_formal_stamp(
        {"tool": "aisbench", "native_process_timeout_s": 240},
        {FORMAL_ENV_ARM: "1", FORMAL_ENV_CARD: "W3-6", FORMAL_ENV_CLEAR: "other"},
    )
    assert stamped["formal_wait_point"]["card"] == "W3-5"
    assert stamped["formal_wait_point"]["clear"] == FORMAL_CLEAR
    assert stamped["formal_wait_point"]["proves_cause"] is False
    assert stamped["formal_wait_point"]["formal_done"] is False
    assert stamped["formal_wait_point"]["launches_benchmark"] is False
    assert stamped["formal_wait_point"]["changes_timeout_default"] is False
    assert stamped["formal_wait_point"]["live_result"] is False
    assert stamped["native_process_timeout_s"] == 240
    other = attach_formal_stamp({"tool": "evalscope"}, {FORMAL_ENV_ARM: "1"})
    assert "formal_wait_point" not in other
    source = ADAPTER.read_text(encoding="utf-8")
    assert "default=240" in source
    assert "FORMAL_ENV_CARD] = FORMAL_CARD" in source
