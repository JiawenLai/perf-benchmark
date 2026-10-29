"""RS-10: full-graph peaks stay unsupported; mismatched replay tok/s are not a ranking."""

from pathlib import Path

import pytest

from benchmarks.agentx_fullgraph_replay import (
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_FORBIDS,
    CLEAR_MEANS,
    CONTEXT_WINDOW,
    KEPT_PHRASE,
    NOT_CLOSED_BY,
    PARENT,
    PUBLISHED_PEAKS,
    STILL_MISSING,
    TIP,
    build_report,
    classify_full_graph,
    classify_replay,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
SGLANG = VALIDATION / "agentx_findings.md"
VLLM = VALIDATION / "agentx_vllm_findings.md"
NORMALIZATION = VALIDATION / "normalization_results.md"
LOCK = ROOT / "researchy/ac-lock-2026-10-29-rs10-agentx-fullgraph-replay.md"
NARRATIVE = ROOT / "docs/research/agentx-fullgraph-replay-2026-10-29.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
ROW = "安全有限链通过；完整图峰值 149837/252709 超过 32768；持续 replay 双方采样/截止取消与 drain 不同"
PUBLISHED_FILES = (COMPARISON, RESULTS, SGLANG, VLLM, NORMALIZATION)


@pytest.fixture(scope="module")
def report():
    return build_report()


def _same_policy(**extra):
    record = {
        "run_id": "rs10-same-policy-1",
        "same_policy": True,
        "sampling_matches": True,
        "cutoff_cancel_matches": True,
        "drain_matches": True,
        "official_tok_s": "14.6",
        "ours_tok_s": "14.7",
    }
    record.update(extra)
    return record


def test_published_peaks_are_unsupported_context_and_not_a_pass(report):
    facts = report["graph_facts"]
    assert facts["context_window"] == CONTEXT_WINDOW == 32768
    assert facts["peaks_input_plus_output"] == list(PUBLISHED_PEAKS) == [149837, 252709]
    assert facts["peak_order_open_row"] == "149837/252709"
    assert facts["peak_order_normalization"] == "252709/149837"
    assert facts["both_peaks_exceed_context"] is True
    assert all(peak > CONTEXT_WINDOW for peak in facts["peaks_input_plus_output"])
    assert facts["full_graph_passed"] is False
    assert facts["painted_green"] is False
    assert facts["silent_failure"] is False
    assert facts["fleet_claim"] is False
    assert facts["soft_ok_label"] == "unsupported_context"
    assert facts["scratch_evidence"]["loaded"] is False
    host = facts["required_context"]
    assert host["role"] == "required_not_measured"
    assert host["phrase"] == "更大上下文"
    assert host["minimum_tokens"] == 252709
    assert host["measured"] is False
    assert host["full_graph_passed"] is False
    assert host["tok_s"] is None
    labeled = report["full_graph"]
    assert labeled["verdict"] == "unsupported_context"
    assert labeled["reason"] == "peak_exceeds_model_context"
    assert labeled["soft_ok"] is True
    assert labeled["full_graph_passed"] is False
    assert labeled["painted_green"] is False
    assert labeled["comparable_continuous_tok_s"] is False
    assert report["full_graph_passed"] is False
    assert report["kept_phrase"] == KEPT_PHRASE
    assert report["still_missing"] == STILL_MISSING
    assert "完整图已通过" not in report["kept_phrase"]


def test_limited_chain_and_root_diagnostic_do_not_upgrade(report):
    chain = report["limited_chain"]
    assert chain["role"] == "limited_safe_chain"
    assert chain["full_graph"] is False
    assert chain["prefixes_are_complete_graphs"] is False
    assert chain["requests"] == 6
    assert chain["success"] == "6/6"
    assert chain["input_tokens"] == 88876
    assert chain["output_tokens"] == 552
    assert chain["engines"] == ["SGLang", "vLLM"]
    assert chain["http_peak_in_flight"] == 1
    assert chain["upgrades_to_full_graph"] is False
    root = chain["root_diagnostic"]
    assert root["index"] == 0
    assert root["input_estimate"] == 458
    assert root["output_budget"] == 20
    assert root["protocol_diagnostic_passed"] is True
    assert root["counts_as_full_graph"] is False
    assert report["graph_facts"]["limited_chain_upgrades_full_graph"] is False
    assert report["graph_facts"]["root_diagnostic_counts_as_full_graph"] is False
    assert report["fleet_claim"] is False


def test_short_chain_upgrade_painted_green_and_invented_pass_are_rejected():
    short = classify_full_graph({"short_chain_is_full_graph": True})
    assert short["verdict"] == "rejected"
    assert short["reason"] == "short_chain_is_not_full_graph"
    assert short["full_graph_passed"] is False
    assert short["soft_ok"] is False
    evidence = classify_full_graph({"full_graph_passed": True, "evidence": "safe_chain"})
    assert evidence["reason"] == "short_chain_is_not_full_graph"
    assert evidence["full_graph_passed"] is False
    words = classify_full_graph({"conclusion": "full graph OK"})
    assert words["reason"] == "short_chain_is_not_full_graph"
    invented = classify_full_graph({"full_graph_passed": True, "context_window": 32768})
    assert invented["reason"] == "invented_full_graph_pass"
    assert invented["full_graph_passed"] is False
    assert invented["painted_green"] is False
    peaks = classify_full_graph({"peaks": [1000, 2000]})
    assert peaks["reason"] == "invented_peaks"
    assert "peaks_input_plus_output" not in peaks
    green = classify_full_graph({"paint_green": True})
    assert green["reason"] == "painted_green"
    assert green["painted_green"] is False
    assert green["full_graph_passed"] is False
    honest = classify_full_graph({"conclusion": "短链成功不代表完整图通过"})
    assert honest["verdict"] == "unsupported_context"
    assert honest["full_graph_passed"] is False
    assert honest["soft_ok"] is True


def test_a_larger_context_pointer_is_not_a_measured_pass():
    pointed = classify_full_graph({"context_window": 262144})
    assert pointed["verdict"] == "required_context_unmeasured"
    assert pointed["reason"] == "larger_context_is_not_a_full_graph_pass"
    assert pointed["context_window"] == 262144
    assert pointed["full_graph_passed"] is False
    assert pointed["soft_ok"] is True
    assert pointed["soft_ok_label"] == "unsupported_context"
    assert pointed["required_context"]["measured"] is False
    assert pointed["peaks_input_plus_output"] == [149837, 252709]
    still_over = classify_full_graph({"context_window": 65536})
    assert still_over["verdict"] == "unsupported_context"
    assert still_over["full_graph_passed"] is False
    assert classify_full_graph({"context_window": "32768"})["reason"] == "context_window_not_exact"
    report = build_report(reverify={"context_window": 262144})
    assert report["full_graph"]["verdict"] == "unsupported_context"
    assert report["full_graph_passed"] is False
    assert report["reverify"]["full_graph"]["verdict"] == "required_context_unmeasured"
    assert report["reverify_accepted"] is True
    assert report["history_rewritten"] is False


def test_replay_policies_differ_and_published_tok_s_are_not_ranked(report):
    replay = report["replay"]
    assert replay["verdict"] == "policy_mismatch"
    assert replay["same_policy_status"] == "not_yet_accepted"
    assert replay["reason"] == "sampling_cutoff_cancel_and_drain_differ"
    assert replay["comparable_continuous_tok_s"] is False
    assert replay["ranked"] is False
    assert replay["official_tok_s"] is None
    assert replay["ours_tok_s"] is None
    assert replay["soft_ok"] is True
    policy = replay["policy"]
    assert policy["sampling_matches"] is False
    assert policy["cutoff_cancel_matches"] is False
    assert policy["drain_matches"] is False
    assert policy["ours_sampling"] == "with_replacement_choice"
    assert policy["official_sampling"] == "sequential"
    assert policy["ours_observed_roots"] == ["C", "A", "A", "C", "B"]
    assert policy["official_order"] == ["A", "B"]
    assert policy["official_stop"] == "cancel_in_flight_at_grace_zero"
    assert policy["ours_stop"] == "stop_new_trees_then_drain"
    assert policy["same_seed_same_sample"] is False
    assert policy["sglang_drain_s"] == "3.719 / 3.779"
    assert policy["vllm_drain_s"] == "3.954/3.762"
    assert policy["vllm_drain_is_approximate"] is True
    facts = report["replay_facts"]
    assert facts["comparable"] is False
    assert facts["ranked"] is False
    assert facts["phrase_is_a_ranking"] is False
    assert facts["sglang_results_phrase"] == "官方约 14.65 tok/s 与本工具约 25.35 tok/s"
    assert len(facts["rows"]) == 8
    assert {row["engine"] for row in facts["rows"]} == {"SGLang", "vLLM"}
    for row in facts["rows"]:
        assert row["comparable"] is False
        assert row["ranked"] is False
    official = [row for row in facts["rows"] if row["tool"] == "official"]
    ours = [row for row in facts["rows"] if row["tool"] == "ours"]
    assert {row["success_cancel"] for row in official} == {"4/1"}
    assert {row["output_tokens"] for row in official} == {"293"}
    assert {row["success_cancel"] for row in ours} == {"8/0"}
    assert {row["output_tokens"] for row in ours} == {"602"}
    assert report["comparable_continuous_tok_s"] is False


def test_mismatched_tok_s_ranking_is_rejected_and_numbers_are_dropped():
    ranked = classify_replay({"comparable": True, "official_tok_s": "14.65", "ours_tok_s": "25.35"})
    assert ranked["verdict"] == "rejected"
    assert ranked["reason"] == "mismatched_tok_s_not_comparable"
    assert ranked["comparable_continuous_tok_s"] is False
    assert ranked["ranked"] is False
    assert ranked["official_tok_s"] is None
    assert ranked["ours_tok_s"] is None
    assert ranked["soft_ok"] is False
    words = classify_replay({"conclusion": "ours is faster"})
    assert words["reason"] == "mismatched_tok_s_not_comparable"
    winner = classify_replay({"faster": "ours", "same_policy": True})
    assert winner["reason"] == "mismatched_tok_s_not_comparable"
    assert winner["ranked"] is False
    attached = classify_replay({"tok_s": "25.35"})
    assert attached["reason"] == "mismatched_tok_s_not_comparable"
    assert attached["tok_s"] is None
    honest = classify_replay({"conclusion": "不能据此宣称本工具更快或判定公式错误"})
    assert honest["verdict"] == "policy_mismatch"
    assert honest["ranked"] is False
    assert honest["comparable_continuous_tok_s"] is False


def test_same_policy_record_does_not_rewrite_or_rank_the_published_rows():
    measured = classify_replay(_same_policy())
    assert measured["verdict"] == "same_policy_recorded"
    assert measured["comparable_continuous_tok_s"] is True
    assert measured["ranked"] is False
    assert measured["published_row_rewritten"] is False
    assert measured["published_populations_comparable"] is False
    assert measured["official_tok_s"] == "14.6"
    assert measured["ours_tok_s"] == "14.7"
    assert measured["full_graph_passed"] is False
    flagged = classify_replay(_same_policy(official_tok_s=None, ours_tok_s=None))
    assert flagged["verdict"] == "not_yet_accepted"
    assert flagged["reason"] == "same_policy_flag_without_measurement"
    assert flagged["comparable_continuous_tok_s"] is False
    assert classify_replay(_same_policy(official_tok_s=14.6))["reason"] == "tok_s_not_exact"
    reused = classify_replay(_same_policy(run_id="agentx-sglang-sonnet-paired"))
    assert reused["reason"] == "new_run_id_required"
    assert reused["official_tok_s"] is None
    partial = classify_replay({
        "same_policy": True,
        "sampling_matches": True,
        "cutoff_cancel_matches": False,
        "drain_matches": True,
        "tok_s": "10",
    })
    assert partial["reason"] == "mismatched_tok_s_not_comparable"
    assert partial["tok_s"] is None
    report = build_report(reverify=_same_policy())
    assert report["replay"]["verdict"] == "policy_mismatch"
    assert report["replay"]["comparable_continuous_tok_s"] is False
    assert report["replay_facts"]["ranked"] is False
    assert report["comparable_continuous_tok_s"] is False
    assert report["reverify"]["replay"]["official_tok_s"] == "14.6"
    assert report["reverify"]["replay"]["ranked"] is False
    assert report["reverify_accepted"] is True
    assert report["history_rewritten"] is False
    absent = classify_replay({"same_policy_reproduced": False, "run_id": "rs10-miss"})
    assert absent["verdict"] == "not_reproduced"
    assert absent["reason"] == "same_policy_replay_not_reproduced"
    assert absent["official_tok_s"] is None
    assert absent["tok_s"] is None
    assert absent["soft_ok"] is True


def test_normalization_43_of_43_is_forbidden(report):
    normalization = report["normalization"]
    assert normalization["claim_43_of_43"] is False
    assert normalization["forbidden"] is True
    assert normalization["sglang_original"] == {
        "pass": 37, "fail": 5, "full_graph_unsupported": 1, "packaged_as_43_of_43": False,
    }
    assert normalization["sglang_latest_selected"]["success"] == 39
    assert normalization["sglang_latest_selected"]["service_or_template_limit"] == 3
    assert normalization["sglang_latest_selected"]["full_graph_over_context"] == 1
    assert normalization["sglang_latest_selected"]["packaged_as_43_of_43"] is False
    assert normalization["vllm_single_round"] == {
        "passed": 38, "failed": 4, "unsupported_context": 1, "packaged_as_43_of_43": False,
    }
    assert normalization["agentx_row"] == "不支持32k；根请求PASS"
    assert normalization["root_diagnostic_counts_as_full_graph"] is False
    assert report["claim_43_of_43"] is False
    claimed = classify_full_graph({"claim_43_of_43": True, "full_graph_passed": True})
    assert claimed["reason"] == "normalization_43_of_43_forbidden"
    assert claimed["claim_43_of_43"] is False
    assert claimed["full_graph_passed"] is False
    text = classify_replay({"conclusion": "Normalization 43/43 passed"})
    assert text["reason"] == "normalization_43_of_43_forbidden"
    assert text["comparable_continuous_tok_s"] is False
    denial = classify_full_graph({"conclusion": "不能说 43/43 全通过"})
    assert denial["verdict"] == "unsupported_context"
    assert denial["claim_43_of_43"] is False


def test_history_anchors_match_and_published_files_stay_put(report):
    before = {path: path.read_bytes() for path in PUBLISHED_FILES}
    again = build_report()
    after = {path: path.read_bytes() for path in before}
    assert before == after
    assert report["history"]["sources_match_published_case"] is True
    assert report["history"]["missing_anchors"] == []
    assert report["history_rewritten"] is False
    assert again["full_graph"]["verdict"] == "unsupported_context"
    assert again["replay"]["verdict"] == "policy_mismatch"
    comparison = COMPARISON.read_text(encoding="utf-8")
    assert ROW in comparison
    assert STILL_MISSING in comparison
    assert "完整图已通过" not in comparison
    results = RESULTS.read_text(encoding="utf-8")
    assert "该数字不是把不同轮次包装为一次 43/43 通过" in results
    assert "不能据此宣称本工具更快" in results


def test_missing_anchor_does_not_invent_a_pass_or_a_ranking():
    texts = {name: path.read_text(encoding="utf-8") for name, path in {
        "comparison": COMPARISON,
        "results": RESULTS,
        "sglang_findings": SGLANG,
        "vllm_findings": VLLM,
        "normalization": NORMALIZATION,
    }.items()}
    texts["results"] = texts["results"].replace(
        "AgentX 原始完整图峰值上下文 149837 / 252709，超过本次 32768 服务上限", ""
    )
    report = build_report(texts=texts)
    assert report["history"]["sources_match_published_case"] is False
    assert any(item.startswith("results:") for item in report["history"]["missing_anchors"])
    assert report["full_graph"]["verdict"] == "unsupported_context"
    assert report["full_graph_passed"] is False
    assert report["replay"]["verdict"] == "policy_mismatch"
    assert report["replay"]["comparable_continuous_tok_s"] is False
    assert report["claim_43_of_43"] is False
    assert report["card_failed"] is False
    assert report["graph_facts"]["peaks_input_plus_output"] == [149837, 252709]


def test_closed_cards_fleet_formula_and_protocol_error_do_not_close_the_card():
    ignored = classify_full_graph({"closed_cards": ["RS-1", "RS-3", "RS-9"]})
    assert ignored["verdict"] == "unsupported_context"
    assert ignored["closed_cards_ignored"] == ["RS-1", "RS-3", "RS-9"]
    assert ignored["not_closed_by"] == list(NOT_CLOSED_BY)
    fleet = classify_full_graph({"fleet_claim": True, "full_graph_passed": True})
    assert fleet["reason"] == "fleet_claim_refused"
    assert fleet["fleet_claim"] is False
    assert fleet["full_graph_passed"] is False
    formula = classify_replay({"change_formula": True, "tok_s": "25"})
    assert formula["reason"] == "formula_change_out"
    assert formula["formula_changed"] is False
    assert formula["tok_s"] is None
    protocol = classify_full_graph({"loosen_protocol_error": True})
    assert protocol["reason"] == "protocol_error_out"
    assert protocol["full_graph_passed"] is False
    dig = classify_replay({"reopen_dig": True})
    assert dig["reason"] == "dig_hold"
    shrink = classify_full_graph({"shrink_core": True})
    assert shrink["reason"] == "soft_core_shrink_out"


def test_a_rejected_reverify_does_not_replace_the_published_labels():
    report = build_report(reverify={
        "full_graph_passed": True,
        "comparable": True,
        "ours_tok_s": "25.35",
        "claim_43_of_43": True,
    })
    assert report["reverify"]["full_graph"]["reason"] == "normalization_43_of_43_forbidden"
    assert report["reverify"]["replay"]["reason"] == "normalization_43_of_43_forbidden"
    assert report["reverify_accepted"] is False
    assert report["full_graph"]["verdict"] == "unsupported_context"
    assert report["full_graph_passed"] is False
    assert report["replay"]["verdict"] == "policy_mismatch"
    assert report["replay"]["comparable_continuous_tok_s"] is False
    assert report["claim_43_of_43"] is False
    assert report["normalization"]["claim_43_of_43"] is False
    assert report["card_failed"] is False
    assert report["formula_changed"] is False


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_invents_nothing_and_a_live_port_starts_no_fleet():
    down = build_report(base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"]["mode"] == "offline"
    assert down["service"]["reason"] == "service_down"
    assert down["service"]["live_agentx_fleet_run"] is False
    assert down["service"]["tok_s"] is None
    assert down["service"]["official_tok_s"] is None
    assert down["service"]["ours_tok_s"] is None
    assert down["service"]["full_graph_passed"] is False
    assert down["service"]["claim_43_of_43"] is False
    assert down["service"]["comparable_continuous_tok_s"] is False
    assert down["service"]["invented_metrics"] is False
    assert down["service"]["soft_ok"] is True
    assert down["service"]["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert down["card_failed"] is False
    assert down["full_graph"]["verdict"] == "unsupported_context"
    up = build_report(base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["reason"] == "live_contrast_not_executed"
    assert up["service"]["live_agentx_fleet_run"] is False
    assert up["service"]["new_run_id"] is None
    assert up["service"]["tok_s"] is None
    assert up["service"]["full_graph_passed"] is False
    assert up["live_agentx_fleet_run"] is False
    idle = build_report()
    assert idle["service"]["mode"] == "offline"
    assert idle["service"]["reason"] == "no_service_requested"


def test_report_cites_the_locked_sources_and_stays_outside_core(report):
    citations = report["citations"]
    assert citations["tip"] == TIP == "b8825c850ca8a8cbedb569dd06d878216de4c72d"
    assert citations["parent"] == PARENT
    assert PARENT.startswith("00b8df98")
    assert citations["parent_pr"] == "#107"
    assert citations["wave"] == "Wave-2 Eng order 4th"
    assert citations["notion"].endswith("40891aaf20ca81d29017fc378fae1688")
    assert citations["lock"].endswith("ac-lock-2026-10-29-rs10-agentx-fullgraph-replay.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert len(citations["gather"]) == 4
    assert citations["gather"][1].endswith("agentx_findings.md")
    assert citations["gather"][2].endswith("agentx_vllm_findings.md")
    assert citations["gather"][3].endswith("normalization_results.md")
    assert report["card"] == CARD == "RS-10"
    assert report["clear"] == CLEAR == "full_graph_and_replay"
    assert report["clear_means"] == CLEAR_MEANS
    assert report["clear_does_not_mean"] == "short-chain=full-graph or 43/43"
    assert list(report["clear_forbids"]) == list(CLEAR_FORBIDS)
    assert report["not_closed_by"] == ["RS-1", "RS-3", "RS-9"]
    assert report["formula_changed"] is False
    assert report["out_of_scope"][:6] == [
        "homepage", "dig", "#91", "RS-2", "RS-6", "embedding/rerank",
    ]
    assert "RS-11" in report["out_of_scope"] and "RS-12" in report["out_of_scope"]
    assert "43/43" in report["out_of_scope"]
    assert "ProtocolError loosen" in report["out_of_scope"]
    module = ROOT / "benchmarks/agentx_fullgraph_replay.py"
    assert "perf_benchmark" not in module.parts
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "agentx_run_pair" not in text


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert "unsupported_context" in document
        assert KEPT_PHRASE in document
        assert "40891aaf20ca81d29017fc378fae1688" in document
        assert "full_graph_and_replay" in document
    assert "short-chain=full-graph or 43/43" in lock
    assert "short-chain=full-graph or 43/43" in narrative
    assert "Eng order 4th" in lock
    assert "00b8df98" in lock
    assert "## RS-1 — cross-tool TTFT" in mapped
    assert "## RS-3 — one AISBench wait" in mapped
    assert "## RS-9 — Observation depth / DCP profiling / overhead contrast" in mapped
    assert "## RS-10 — AgentX full graph and continuous replay" in mapped
    assert "RS-1, RS-3, and RS-9 being done does not close RS-10" in mapped
    assert "Not in this file: dig, homepage, #91, RS-2, RS-4, RS-5, RS-6, RS-7, RS-8, RS-11, RS-12, embedding/rerank." in mapped
    assert ROW in COMPARISON.read_text(encoding="utf-8")
