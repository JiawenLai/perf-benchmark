"""RS-12: all-success is not a fail/cancel population, and ITL intervals were not rebuilt."""

import json
from pathlib import Path

import pytest

from benchmarks.fail_cancel_itl import (
    ACCEPTANCE,
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_FORBIDS,
    CLEAR_MEANS,
    CONTRAST_STATUS,
    EVENT_TOKEN_SENTENCE,
    ITL_LABEL,
    ITL_REBUILD_STATUS,
    KEPT_PHRASE,
    MISMATCH_LABEL,
    NOT_CLOSED_BY,
    PARENT,
    POPULATION_LABEL,
    STILL_MISSING,
    TIP,
    build_report,
    classify_case,
    published_limits,
    published_mismatch,
    published_population,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
SGLANG = VALIDATION / "sglang_seven_tool_results.md"
VLLM = VALIDATION / "vllm_seven_tool_results.md"
NATURAL_EOS = VALIDATION / "natural_eos_control_results.md"
FAILED_FACTS = VALIDATION / "failed_facts_audit.md"
CACHE_FILES = (
    VALIDATION / "cache_sglang_results.md",
    VALIDATION / "cache_vllm_results.md",
    VALIDATION / "cache_validation.md",
)
LOCK = ROOT / "researchy/ac-lock-2026-10-29-rs12-fail-cancel-itl.md"
NARRATIVE = ROOT / "docs/research/fail-cancel-itl-2026-10-29.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
PUBLISHED_FILES = (
    COMPARISON, RESULTS, SGLANG, VLLM, NATURAL_EOS, FAILED_FACTS, *CACHE_FILES,
)


@pytest.fixture(scope="module")
def report():
    return build_report()


def test_main_comparison_is_success_only_and_itl_intervals_are_absent(report):
    population = report["population_facts"]
    assert population["main_comparison_all_success"] is True
    assert population["published_complete_group"] == "16 成功、0 失败、0 取消"
    assert population["counts_are_a_verified_fail_rate"] is False
    assert population["counts_are_a_verified_cancel_rate"] is False
    assert population["nonzero_fail_cancel_population"] is False
    assert population["dedicated_contrast"] is False
    assert population["fail_rate"] is None
    assert population["cancel_rate"] is None
    assert population["fail_rate_verified"] is False
    assert population["cancel_rate_verified"] is False
    assert population["aisbench_stall_is_not_this_contrast"] is True
    assert population["guidellm_short_close_is_not_this_contrast"] is True
    assert population["normalization_failures_are_not_this_contrast"] is True
    assert population["failed_facts_audit_is_not_this_contrast"] is True
    assert population["soft_ok_label"] == POPULATION_LABEL == "success_only_not_fail_cancel"
    assert population["fail_cancel_contrast_status"] == CONTRAST_STATUS
    assert population["acceptance"] == ACCEPTANCE == "not_yet_accepted"
    assert population["painted_green"] is False
    host = population["required_contrast"]
    assert host["role"] == "required_not_measured"
    assert host["must_be_dedicated_nonzero_fail_cancel"] is True
    assert host["must_persist_or_rebuild_per_interval_itl"] is True
    assert host["measured"] is False
    assert host["executed"] is False
    assert host["fail_rate"] is None
    assert host["itl_p99"] is None
    itl = report["itl_facts"]
    assert itl["checked"] == ["event_interval_count", "telescope_mean"]
    assert itl["per_interval_persisted"] is False
    assert itl["per_interval_rebuilt"] is False
    assert itl["percentiles_rebuilt"] is False
    assert itl["stddev_rebuilt"] is False
    assert itl["itl_p50"] is None
    assert itl["itl_p99"] is None
    assert itl["itl_stddev"] is None
    assert itl["soft_ok_label"] == ITL_LABEL == "itl_interval_not_persisted"
    assert itl["rebuild_status"] == ITL_REBUILD_STATUS == "itl_rebuild_pending"
    assert itl["acceptance"] == "not_yet_accepted"
    mismatch = report["mismatch_facts"]
    assert mismatch == published_mismatch()
    assert mismatch["label"] == MISMATCH_LABEL == "event_vs_token_itl_non_bug"
    assert mismatch["product_bug"] is False
    assert mismatch["fix_applied"] is False
    assert mismatch["non_bug"] is True
    assert mismatch["event_itl_denominator"] == "N_events−1"
    assert mismatch["token_itl_denominator"] == "completion_tokens−1"
    assert mismatch["token_itl_aligns_with"] == "TPOT"
    assert mismatch["published_sentence"] == EVENT_TOKEN_SENTENCE
    case = report["case"]
    assert case["verdict"] == "success_only_not_fail_cancel"
    assert case["population"]["verdict"] == "success_only_not_fail_cancel"
    assert case["population"]["fail_cancel_contrast_status"] == "fail_cancel_contrast_pending"
    assert case["population"]["acceptance"] == "not_yet_accepted"
    assert case["population"]["fail_rate"] is None
    assert case["itl"]["verdict"] == "itl_interval_not_persisted"
    assert case["itl"]["rebuild_status"] == "itl_rebuild_pending"
    assert case["itl"]["itl_p50"] is None
    assert case["itl"]["itl_p99"] is None
    assert case["itl"]["itl_stddev"] is None
    assert case["event_vs_token"]["verdict"] == "event_vs_token_itl_non_bug"
    assert case["event_vs_token"]["product_bug"] is False
    assert case["soft_ok"] is True
    assert report["fail_rate"] is None
    assert report["cancel_rate"] is None
    assert report["itl_p50"] is None
    assert report["itl_p99"] is None
    assert report["itl_stddev"] is None
    assert report["product_bug"] is False
    assert report["kept_phrase"] == KEPT_PHRASE
    assert report["still_missing"] == STILL_MISSING
    assert report["soft_ok_keys"] == [
        "success_only_not_fail_cancel",
        "fail_cancel_contrast_pending",
        "not_yet_accepted",
        "itl_interval_not_persisted",
        "itl_rebuild_pending",
        "event_vs_token_itl_non_bug",
    ]


@pytest.mark.parametrize("limit", published_limits())
def test_published_limit_sentences_stay_soft_ok(limit):
    labeled = classify_case({"conclusion": limit})
    assert labeled["verdict"] == "success_only_not_fail_cancel"
    assert labeled["soft_ok"] is True
    assert labeled["fail_rate"] is None
    assert labeled["cancel_rate"] is None
    assert labeled["itl_p50"] is None
    assert labeled["itl_p99"] is None
    assert labeled["itl_stddev"] is None
    assert labeled["product_bug"] is False
    assert labeled["fix_applied"] is False
    assert labeled["population"]["verdict"] == "success_only_not_fail_cancel"
    assert labeled["itl"]["verdict"] == "itl_interval_not_persisted"
    assert labeled["event_vs_token"]["verdict"] == "event_vs_token_itl_non_bug"


def test_zero_counts_in_prose_are_not_a_verified_rate():
    prose = classify_case({"conclusion": "正常完整组为每轮 16 成功、0 失败、0 取消"})
    assert prose["verdict"] == "success_only_not_fail_cancel"
    assert prose["fail_rate"] is None
    assert prose["cancel_rate"] is None
    short = classify_case({"note": "0 失败、0 取消"})
    assert short["soft_ok"] is True
    assert short["fail_rate"] is None
    assert short["population"]["dedicated_contrast"] is False
    facts = published_population()
    assert facts["fail_rate"] is None
    assert facts["cancel_rate"] is None
    assert facts["counts_are_a_verified_fail_rate"] is False


def test_invented_fail_and_cancel_rates_are_dropped():
    number = classify_case({"fail_rate": 0.125, "cancel_rate": "3%"})
    assert number["verdict"] == "rejected"
    assert number["reason"] == "invented_fail_cancel_rate"
    assert number["soft_ok"] is False
    assert number["fail_rate"] is None
    assert number["cancel_rate"] is None
    dumped = json.dumps(number)
    assert "0.125" not in dumped
    assert "3%" not in dumped
    zero = classify_case({"fail_rate": 0, "cancel_rate": 0})
    assert zero["reason"] == "invented_fail_cancel_rate"
    assert zero["fail_rate"] is None
    assert zero["cancel_rate"] is None
    assert zero["population"]["fail_rate"] is None
    words = classify_case({"conclusion": "fail rate is 0 because every request succeeded"})
    assert words["reason"] == "invented_fail_cancel_rate"
    assert words["fail_rate"] is None
    chinese = classify_case({"claim": "失败率为 0，取消率是 0，已经验收"})
    assert chinese["reason"] == "invented_fail_cancel_rate"
    assert "已经验收" not in json.dumps(chinese)
    verified = classify_case({"fail_rate_verified": True})
    assert verified["reason"] == "invented_fail_cancel_rate"
    assert verified["painted_green"] is False


def test_success_only_does_not_become_a_fail_cancel_pass():
    done = classify_case({"fail_cancel_done": True, "fail_rate": 0})
    assert done["reason"] == "invented_fail_cancel_rate"
    assert done["fail_rate"] is None
    words = classify_case({"conclusion": "all-success verifies fail/cancel"})
    assert words["reason"] == "success_only_is_not_fail_cancel_done"
    assert words["soft_ok"] is False
    assert words["population"]["verdict"] == "rejected"
    assert words["population"]["dedicated_contrast"] is False
    chinese = classify_case({"claim": "全成功即失败取消已验收"})
    assert chinese["reason"] == "success_only_is_not_fail_cancel_done"
    flag = classify_case({"success_only_closes_population": True})
    assert flag["reason"] == "success_only_is_not_fail_cancel_done"
    assert flag["acceptance"] == "not_yet_accepted"


def test_invented_itl_percentiles_are_dropped():
    number = classify_case({"itl_p50": 4.5, "itl_p99": 12.5, "itl_stddev": 1.25})
    assert number["verdict"] == "rejected"
    assert number["reason"] == "invented_itl"
    assert number["itl_p50"] is None
    assert number["itl_p99"] is None
    assert number["itl_stddev"] is None
    assert number["itl"]["per_interval_persisted"] is False
    assert number["itl"]["per_interval_rebuilt"] is False
    dumped = json.dumps(number)
    assert "4.5" not in dumped
    assert "12.5" not in dumped
    assert "1.25" not in dumped
    text = classify_case({"conclusion": "itl p99 is 12.5 ms"})
    assert text["reason"] == "invented_itl"
    assert "12.5" not in json.dumps(text)
    chinese = classify_case({"note": "逐间隔 p50 为 3，标准差已重建"})
    assert chinese["reason"] == "invented_itl"
    assert chinese["itl_p50"] is None
    zero = classify_case({"interval_stddev": 0})
    assert zero["reason"] == "invented_itl"
    assert zero["itl_stddev"] is None
    claimed = classify_case({"per_interval_persisted": True, "itl_p99_ms": "9"})
    assert claimed["reason"] == "invented_itl"
    assert claimed["itl_p99"] is None


def test_event_itl_versus_token_itl_is_not_a_product_bug():
    honest = classify_case({"conclusion": EVENT_TOKEN_SENTENCE})
    assert honest["verdict"] == "success_only_not_fail_cancel"
    assert honest["product_bug"] is False
    assert honest["fix_applied"] is False
    assert honest["event_vs_token"]["verdict"] == "event_vs_token_itl_non_bug"
    assert honest["event_vs_token"]["non_bug"] is True
    bug = classify_case({"product_bug": True, "itl_p99": 8})
    assert bug["reason"] == "invented_itl"
    assert bug["product_bug"] is False
    assert bug["itl_p99"] is None
    flag = classify_case({"treat_mismatch_as_bug": True})
    assert flag["reason"] == "mismatch_is_not_a_product_bug"
    assert flag["product_bug"] is False
    assert flag["fix_applied"] is False
    assert flag["event_vs_token"]["verdict"] == "rejected"
    words = classify_case({"claim": "Event-ITL vs token-ITL mismatch is a product bug"})
    assert words["reason"] == "mismatch_is_not_a_product_bug"
    assert words["fix_applied"] is False
    fix = classify_case({"fix_mismatch": True, "conclusion": "fix the itl mismatch"})
    assert fix["reason"] == "mismatch_is_not_a_product_bug"
    assert fix["fix_applied"] is False
    assert fix["live_itl_rebuild"] is False


def test_incidental_failures_are_not_the_dedicated_contrast():
    stall = classify_case({"aisbench_is_the_contrast": True, "cancel_rate": 0.2})
    assert stall["reason"] == "invented_fail_cancel_rate"
    assert stall["cancel_rate"] is None
    assert "0.2" not in json.dumps(stall)
    guide = classify_case({"guidellm_shortfall_is_the_contrast": True})
    assert guide["reason"] == "incidental_case_is_not_the_contrast"
    assert guide["fail_rate"] is None
    embed = classify_case({"conclusion": "embedding failure is the contrast"})
    assert embed["reason"] == "incidental_case_is_not_the_contrast"
    assert embed["population"]["dedicated_contrast"] is False
    audit = classify_case({"failed_facts_audit_is_the_contrast": True, "fail_rate": 1})
    assert audit["reason"] == "invented_fail_cancel_rate"
    assert audit["fail_rate"] is None
    denial = classify_case({
        "conclusion": "这四个 Run 没有非零取消或混合成功/失败，不能称这些路径已真实服务验收。",
    })
    assert denial["verdict"] == "success_only_not_fail_cancel"
    assert denial["fail_rate"] is None


def test_not_reproduced_and_unexecuted_evidence_invent_nothing():
    absent = classify_case({"contrast_reproduced": False, "run_id": "rs12-miss"})
    assert absent["verdict"] == "not_reproduced"
    assert absent["reason"] == "dedicated_contrast_not_reproduced"
    assert absent["soft_ok"] is True
    assert absent["fail_rate"] is None
    assert absent["itl_p99"] is None
    assert absent["population"]["verdict"] == "not_reproduced"
    assert absent["population"]["fail_cancel_contrast_status"] == "fail_cancel_contrast_pending"
    assert absent["itl"]["verdict"] == "itl_interval_not_persisted"
    assert absent["acceptance"] == "not_yet_accepted"
    assert "rs12-miss" not in json.dumps(absent)
    smuggled = classify_case({"reproduced": False, "itl_p50": "8"})
    assert smuggled["reason"] == "invented_itl"
    assert smuggled["itl_p50"] is None
    assert smuggled["verdict"] == "rejected"
    measured = classify_case({"fail_cancel_contrast_measured": True})
    assert measured["reason"] == "contrast_not_executed"
    assert measured["fail_rate"] is None
    assert measured["live_fail_cancel_run"] is False
    rebuilt = classify_case({"itl_rebuilt": True})
    assert rebuilt["reason"] == "itl_evidence_not_observed"
    assert rebuilt["itl_p99"] is None
    assert rebuilt["itl"]["per_interval_rebuilt"] is False
    persisted = classify_case({"percentiles_rebuilt": True})
    assert persisted["reason"] == "itl_evidence_not_observed"
    assert persisted["live_itl_rebuild"] is False


def test_history_anchors_match_and_published_files_stay_put(report):
    before = {path: path.read_bytes() for path in PUBLISHED_FILES}
    again = build_report()
    after = {path: path.read_bytes() for path in before}
    assert before == after
    assert report["history"]["sources_match_published_case"] is True
    assert report["history"]["missing_anchors"] == []
    assert report["history_rewritten"] is False
    assert again["case"]["verdict"] == "success_only_not_fail_cancel"
    comparison = COMPARISON.read_text(encoding="utf-8")
    assert "真实失败/取消统计与 ITL 细分核验" in comparison
    assert KEPT_PHRASE in comparison
    assert STILL_MISSING in comparison
    results = RESULTS.read_text(encoding="utf-8")
    assert EVENT_TOKEN_SENTENCE in results
    assert "构成本项目 bug" in results


def test_missing_anchor_does_not_invent_a_rate_or_a_percentile():
    texts = {name: path.read_text(encoding="utf-8") for name, path in {
        "comparison": COMPARISON,
        "results": RESULTS,
        "sglang": SGLANG,
        "vllm": VLLM,
        "natural_eos": NATURAL_EOS,
        "failed_facts": FAILED_FACTS,
    }.items()}
    texts["comparison"] = texts["comparison"].replace("真实失败/取消统计与 ITL 细分核验", "")
    report = build_report(texts=texts)
    assert report["history"]["sources_match_published_case"] is False
    assert any(item.startswith("comparison:") for item in report["history"]["missing_anchors"])
    assert report["case"]["verdict"] == "success_only_not_fail_cancel"
    assert report["fail_rate"] is None
    assert report["itl_p99"] is None
    assert report["product_bug"] is False
    assert report["card_failed"] is False
    assert report["population_facts"]["main_comparison_all_success"] is True
    assert report["itl_facts"]["per_interval_persisted"] is False


def test_closed_cards_formula_protocol_and_history_do_not_close_the_card():
    ignored = classify_case({"closed_cards": ["RS-1", "RS-3", "RS-9", "RS-10", "RS-11"]})
    assert ignored["verdict"] == "success_only_not_fail_cancel"
    assert ignored["closed_cards_ignored"] == ["RS-1", "RS-3", "RS-9", "RS-10", "RS-11"]
    assert ignored["not_closed_by"] == list(NOT_CLOSED_BY)
    assert ignored["fail_rate"] is None
    close = classify_case({"close_rs12": True, "fail_rate": 1})
    assert close["reason"] == "invented_fail_cancel_rate"
    assert close["fail_rate"] is None
    priors = classify_case({"closed_by_prior_cards": True})
    assert priors["reason"] == "prior_cards_do_not_close"
    assert priors["soft_ok"] is False
    words = classify_case({"claim": "RS-11 closes RS-12"})
    assert words["reason"] == "prior_cards_do_not_close"
    formula = classify_case({"change_formula": True, "itl_p99": 5})
    assert formula["reason"] == "formula_change_out"
    assert formula["formula_changed"] is False
    assert formula["itl_p99"] is None
    protocol = classify_case({"loosen_protocol_error": True})
    assert protocol["reason"] == "protocol_error_out"
    assert protocol["product_bug"] is False
    dig = classify_case({"reopen_dig": True})
    assert dig["reason"] == "dig_hold"
    shrink = classify_case({"shrink_core": True})
    assert shrink["reason"] == "soft_core_shrink_out"
    rewrite = classify_case({"rewrite_usage_cache": True, "fail_rate": 0.5})
    assert rewrite["reason"] == "history_rewrite_forbidden"
    assert rewrite["history_rewritten"] is False
    assert rewrite["fail_rate"] is None
    assert "0.5" not in json.dumps(rewrite)
    cache = classify_case({"conclusion": "rewrite the cache table"})
    assert cache["reason"] == "history_rewrite_forbidden"
    assert cache["published_row_rewritten"] is False
    redo = classify_case({"redo_prior_card": True})
    assert redo["reason"] == "prior_card_redo_out"


def test_a_rejected_reverify_does_not_replace_the_published_label():
    report = build_report(reverify={
        "fail_rate": 0.125,
        "cancel_rate": 0.25,
        "itl_p50": 4.5,
        "itl_p99": 12.5,
        "itl_stddev": 1.25,
        "product_bug": True,
        "close_rs12": True,
    })
    assert report["reverify"]["reason"] == "invented_fail_cancel_rate"
    assert report["reverify"]["fail_rate"] is None
    assert report["reverify"]["itl_p99"] is None
    assert report["reverify"]["product_bug"] is False
    dumped = json.dumps(report["reverify"])
    assert "0.125" not in dumped
    assert "12.5" not in dumped
    assert "1.25" not in dumped
    assert report["reverify_accepted"] is False
    assert report["case"]["verdict"] == "success_only_not_fail_cancel"
    assert report["case"]["itl"]["verdict"] == "itl_interval_not_persisted"
    assert report["case"]["event_vs_token"]["verdict"] == "event_vs_token_itl_non_bug"
    assert report["fail_rate"] is None
    assert report["itl_stddev"] is None
    assert report["product_bug"] is False
    assert report["card_failed"] is False
    assert report["formula_changed"] is False
    assert report["history_rewritten"] is False
    assert report["population_facts"]["fail_cancel_contrast_status"] == "fail_cancel_contrast_pending"


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_invents_nothing_and_a_live_port_starts_no_run():
    down = build_report(base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"]["mode"] == "offline"
    assert down["service"]["reason"] == "service_down"
    assert down["service"]["live_fail_cancel_run"] is False
    assert down["service"]["live_itl_rebuild"] is False
    assert down["service"]["fail_rate"] is None
    assert down["service"]["cancel_rate"] is None
    assert down["service"]["itl_p50"] is None
    assert down["service"]["itl_p99"] is None
    assert down["service"]["itl_stddev"] is None
    assert down["service"]["product_bug"] is False
    assert down["service"]["new_run_id"] is None
    assert down["service"]["soft_ok"] is True
    assert down["service"]["population_label"] == "success_only_not_fail_cancel"
    assert down["service"]["itl_label"] == "itl_interval_not_persisted"
    assert down["service"]["mismatch_label"] == "event_vs_token_itl_non_bug"
    assert down["service"]["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert down["card_failed"] is False
    assert down["case"]["verdict"] == "success_only_not_fail_cancel"
    up = build_report(base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["reason"] == "live_contrast_not_executed"
    assert up["service"]["live_fail_cancel_run"] is False
    assert up["service"]["live_itl_rebuild"] is False
    assert up["service"]["new_run_id"] is None
    assert up["service"]["fail_rate"] is None
    assert up["service"]["itl_p99"] is None
    assert up["live_fail_cancel_run"] is False
    idle = build_report()
    assert idle["service"]["mode"] == "offline"
    assert idle["service"]["reason"] == "no_service_requested"
    assert idle["service"]["invented_metrics"] is False


def test_report_cites_the_locked_sources_and_stays_outside_core(report):
    citations = report["citations"]
    assert citations["tip"] == TIP == "aa0f3921536e8834b426470cfd47f1604abaf594"
    assert citations["parent"] == PARENT == "26cfc87866c68aaf0d750c4b033c8b7178be7448"
    assert citations["tip_pr"] == "#109"
    assert citations["parent_pr"] == "#108"
    assert citations["wave"] == "Wave-2 Eng order 6th"
    assert citations["notion"].endswith("40891aaf20ca81b9b5c9cf629139ca29")
    assert citations["lock"].endswith("ac-lock-2026-10-29-rs12-fail-cancel-itl.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["gather"] == (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/natural_eos_control_results.md",
        "benchmarks/real_serving_validation_2026_10_28/failed_facts_audit.md",
    )
    assert report["card"] == CARD == "RS-12"
    assert report["clear"] == CLEAR == "fail_cancel_and_itl"
    assert report["clear_means"] == CLEAR_MEANS
    assert report["clear_means"] == "fail/cancel population honesty + per-interval ITL honesty"
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert list(report["clear_forbids"]) == list(CLEAR_FORBIDS)
    assert report["not_closed_by"] == ["RS-1", "RS-3", "RS-9", "RS-10", "RS-11"]
    assert report["do_not_redo"] == ["RS-1", "RS-3", "RS-9", "RS-10", "RS-11"]
    assert report["formula_changed"] is False
    assert report["out_of_scope"] == [
        "homepage", "dig", "#91", "RS-2", "RS-6", "embedding/rerank",
        "soft-core shrink", "formula change", "ProtocolError loosen",
    ]
    module = ROOT / "benchmarks/fail_cancel_itl.py"
    assert "perf_benchmark" not in module.parts
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "urlopen(" not in text.split("def service_probe", 1)[0]


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert "fail_cancel_and_itl" in document
        assert "fail/cancel population honesty + per-interval ITL honesty" in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert KEPT_PHRASE in document
        assert STILL_MISSING in document
        assert "40891aaf20ca81b9b5c9cf629139ca29" in document
        assert "success_only_not_fail_cancel" in document
        assert "fail_cancel_contrast_pending" in document
        assert "not_yet_accepted" in document
        assert "itl_interval_not_persisted" in document
        assert "itl_rebuild_pending" in document
        assert "event_vs_token_itl_non_bug" in document
    assert "Eng order 6th" in lock
    assert PARENT in lock
    assert "does not merge" in lock
    assert "失败率已验证" not in narrative
    assert "## RS-1 — cross-tool TTFT" in mapped
    assert "## RS-3 — one AISBench wait" in mapped
    assert "## RS-9 — Observation depth / DCP profiling / overhead contrast" in mapped
    assert "## RS-10 — AgentX full graph and continuous replay" in mapped
    assert "## RS-11 — high concurrency, long steady state, and tail latency" in mapped
    assert "## RS-12 — fail/cancel population and per-interval ITL" in mapped
    assert "RS-1, RS-3, RS-9, RS-10, and RS-11 being done does not close RS-12" in mapped
    assert "RS-1, RS-3, RS-9, and RS-10 being done does not close RS-11" in mapped
    footer = (
        "Not in this file: dig, homepage, #91, RS-2, RS-4, RS-5, RS-6, RS-7, RS-8, "
        "embedding/rerank."
    )
    assert footer in mapped
    assert "RS-11, RS-12" not in mapped
    assert KEPT_PHRASE in COMPARISON.read_text(encoding="utf-8")


def test_soft_core_does_not_grow_and_stays_under_the_cap():
    from perf_benchmark.plugins import create_registry
    from tests.core.test_code_size import HEAD_PATHS, SOFT_LIMIT, _counts, _head_files, _source

    root = ROOT / "perf_benchmark"
    registry = create_registry()
    concrete = {
        Path(*registry.resolve(stage, name).factory.__module__.split(".")[1:4])
        for stage in registry.STAGES
        for name in registry.names(stage)
    }
    files = {
        path.relative_to(root): len(path.read_text().splitlines())
        for path in root.rglob("*")
        if path.is_file() and _source(path.relative_to(root))
    }
    counts = _counts(files, concrete)
    head = _head_files(root)
    assert head is not None
    baseline = _counts(head, concrete)
    for path, category in HEAD_PATHS.items():
        lines = head.get(Path(path), 0)
        baseline["core"] -= lines
        baseline[category] += lines
    assert counts["core"] <= SOFT_LIMIT
    assert counts["core"] <= 11000
    assert counts["core"] - baseline["core"] == 0
