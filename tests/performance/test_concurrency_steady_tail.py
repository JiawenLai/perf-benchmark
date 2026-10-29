"""RS-11: the C1/C4×16×2 batch is not C1000, GPU saturation, or a stable p99."""

import json
from pathlib import Path

import pytest

from benchmarks.concurrency_steady_tail import (
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_FORBIDS,
    CLEAR_MEANS,
    CONCURRENCY_CAPS,
    CONCURRENCY_LABELS,
    KEPT_PHRASE,
    NOT_CLOSED_BY,
    PARENT,
    REPEATS,
    REQUESTS_PER_GROUP,
    STILL_MISSING,
    TIP,
    build_report,
    classify_batch,
    published_batch,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
README = VALIDATION / "README.md"
SGLANG = VALIDATION / "sglang_seven_tool_results.md"
VLLM = VALIDATION / "vllm_seven_tool_results.md"
NATURAL_EOS = VALIDATION / "natural_eos_control_results.md"
LOCK = ROOT / "researchy/ac-lock-2026-10-29-rs11-concurrency-steady-tail.md"
NARRATIVE = ROOT / "docs/research/concurrency-steady-tail-2026-10-29.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
ROW = "本次仅 C1/C4、16 请求、两重复"
PUBLISHED_FILES = (COMPARISON, RESULTS, README, SGLANG, VLLM, NATURAL_EOS)


@pytest.fixture(scope="module")
def report():
    return build_report()


def test_published_batch_is_a_small_sample_and_not_a_fleet_acceptance(report):
    facts = report["batch_facts"]
    assert facts["shape"] == "C1/C4×16×2"
    assert facts["concurrency_labels"] == list(CONCURRENCY_LABELS) == ["C1", "C4"]
    assert facts["concurrency_caps"] == list(CONCURRENCY_CAPS) == [1, 4]
    assert facts["concurrency_cap_meaning"] == "C1/C4 分别表示并发上限 1/4"
    assert facts["requests_per_group"] == REQUESTS_PER_GROUP == 16
    assert facts["repeats"] == REPEATS == 2
    assert facts["planned_groups_per_engine"] == 56
    assert facts["planned_measurement_requests_per_engine"] == 896
    assert facts["planned_total_is_serial_small_groups"] is True
    assert facts["planned_total_is_not_concurrency"] is True
    assert facts["c1000"] is False
    assert facts["c1000_calibration_ran"] is False
    assert facts["c1000_passed"] is False
    assert facts["gpu_saturated"] is False
    assert facts["stable_p99"] is False
    assert facts["high_concurrency_acceptance"] is False
    assert facts["long_steady_state_acceptance"] is False
    assert facts["tail_latency_acceptance"] is False
    assert facts["p99"] is None
    assert facts["p99_rank"] is None
    assert facts["ranked"] is False
    assert facts["fleet_claim"] is False
    assert facts["painted_green"] is False
    assert facts["soft_ok_label"] == "small_sample_not_fleet"
    assert facts["scheduled_acceptance_status"] == "scheduled_acceptance_pending"
    assert facts["acceptance"] == "not_yet_accepted"
    host = facts["required_acceptance"]
    assert host["role"] == "required_not_measured"
    assert host["phrase"] == "固定空闲压测机上的预定同条件验收"
    assert host["kind"] == "scheduled_same_condition_acceptance"
    assert host["host"] == "fixed_idle_load_machine"
    assert host["must_be_fixed_idle_load_machine"] is True
    assert host["must_be_same_condition"] is True
    assert host["must_be_scheduled_in_advance"] is True
    assert host["appointment_recorded"] is False
    assert host["measured"] is False
    assert host["executed"] is False
    assert host["p99"] is None
    assert host["c1000_passed"] is False
    labeled = report["batch"]
    assert labeled["verdict"] == "small_sample_not_fleet"
    assert labeled["reason"] == "c1_c4_16_by_2_is_not_c1000_gpu_or_stable_p99"
    assert labeled["soft_ok"] is True
    assert labeled["scheduled_acceptance_status"] == "scheduled_acceptance_pending"
    assert labeled["acceptance"] == "not_yet_accepted"
    assert labeled["c1000_passed"] is False
    assert labeled["gpu_saturated"] is False
    assert labeled["stable_p99"] is False
    assert labeled["p99"] is None
    assert labeled["ranked"] is False
    assert labeled["extrapolated"] is False
    assert report["c1000_passed"] is False
    assert report["gpu_saturated"] is False
    assert report["stable_p99"] is False
    assert report["p99"] is None
    assert report["ranked"] is False
    assert report["kept_phrase"] == KEPT_PHRASE == ROW
    assert report["still_missing"] == STILL_MISSING
    assert "C1000 已通过" not in report["kept_phrase"]
    assert "稳定 p99 已通过" not in report["still_missing"]


@pytest.mark.parametrize("limit", published_batch()["published_limits"])
def test_published_limit_sentences_stay_soft_ok(limit):
    labeled = classify_batch({"conclusion": limit})
    assert labeled["verdict"] == "small_sample_not_fleet"
    assert labeled["soft_ok"] is True
    assert labeled["p99"] is None
    assert labeled["c1000_passed"] is False
    assert labeled["gpu_saturated"] is False
    assert labeled["stable_p99"] is False
    assert labeled["ranked"] is False
    assert labeled["extrapolated"] is False


def test_small_sample_extrapolation_is_rejected_and_drops_numbers():
    flagged = classify_batch({"extrapolate": True, "p99_ms": "12.5", "c1000_passed": True})
    assert flagged["verdict"] == "rejected"
    assert flagged["reason"] == "small_sample_extrapolation_forbidden"
    assert flagged["extrapolated"] is True
    assert flagged["soft_ok"] is False
    assert flagged["p99"] is None
    assert flagged["p99_ms"] is None
    assert flagged["c1000_passed"] is False
    assert flagged["ranked"] is False
    assert "12.5" not in json.dumps(flagged)
    words = classify_batch({"conclusion": "this batch is C1000"})
    assert words["reason"] == "small_sample_extrapolation_forbidden"
    assert words["c1000_passed"] is False
    chinese = classify_batch({"claim": "把小样本当作 C1000 排名"})
    assert chinese["reason"] == "small_sample_extrapolation_forbidden"
    assert chinese["p99_rank"] is None
    shape = classify_batch({"concurrency": 1000, "p99": "9"})
    assert shape["reason"] == "small_sample_extrapolation_forbidden"
    assert shape["p99"] is None
    assert shape["concurrency_caps"] == [1, 4]
    assert shape["requests_per_group"] == 16
    total = classify_batch({"treat_planned_total_as_concurrency": True, "concurrency": 896})
    assert total["reason"] == "small_sample_extrapolation_forbidden"
    assert total["c1000_passed"] is False
    relabel = classify_batch({"concurrency_labels": ["C1000"], "repeats": 30})
    assert relabel["reason"] == "small_sample_extrapolation_forbidden"
    assert relabel["repeats"] == 2
    assert relabel["concurrency_labels"] == ["C1", "C4"]
    honest = classify_batch({"conclusion": "不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论"})
    assert honest["verdict"] == "small_sample_not_fleet"
    assert honest["extrapolated"] is False
    assert honest["soft_ok"] is True


def test_invented_p99_numbers_and_ranks_are_dropped():
    number = classify_batch({"p99_ms": 12.5, "ttft_p99": "3.25"})
    assert number["verdict"] == "rejected"
    assert number["reason"] == "invented_p99"
    assert number["p99"] is None
    assert number["p99_ms"] is None
    assert number["ranked"] is False
    assert number["stable_p99"] is False
    assert number["soft_ok"] is False
    dumped = json.dumps(number)
    assert "12.5" not in dumped
    assert "3.25" not in dumped
    text = classify_batch({"conclusion": "p99 is 12.5 ms"})
    assert text["reason"] == "invented_p99"
    assert "12.5" not in json.dumps(text)
    rank = classify_batch({"ranked": True, "winner": "ours"})
    assert rank["reason"] == "invented_p99"
    assert rank["ranked"] is False
    assert "ours" not in json.dumps(rank)
    words = classify_batch({"note": "p99 ranking"})
    assert words["reason"] == "invented_p99"
    assert words["p99_rank"] is None
    tail = classify_batch({"claim": "尾延迟排名已经出来了"})
    assert tail["reason"] == "invented_p99"
    zero = classify_batch({"tail_p99": 0})
    assert zero["reason"] == "invented_p99"
    assert zero["p99"] is None
    same_shape = classify_batch({
        "requests_per_group": 16,
        "repeats": 2,
        "concurrency_caps": [1, 4],
        "concurrency_labels": ["C1", "C4"],
        "c1000_passed": False,
        "gpu_saturated": False,
        "stable_p99": False,
    })
    assert same_shape["verdict"] == "small_sample_not_fleet"
    assert same_shape["p99"] is None


def test_invented_c1000_gpu_saturation_and_stable_p99_are_rejected():
    passed = classify_batch({"c1000_passed": True})
    assert passed["reason"] == "invented_c1000"
    assert passed["c1000_passed"] is False
    assert passed["p99"] is None
    assert passed["painted_green"] is False
    sentence = classify_batch({"conclusion": "C1000 已通过"})
    assert sentence["reason"] == "invented_c1000"
    gpu = classify_batch({"gpu_saturated": True, "p99_ms": "1"})
    assert gpu["reason"] == "invented_gpu_saturation"
    assert gpu["gpu_saturated"] is False
    assert gpu["p99_ms"] is None
    gpu_words = classify_batch({"claim": "GPU 饱和已证实"})
    assert gpu_words["reason"] == "invented_gpu_saturation"
    stable = classify_batch({"stable_p99": True})
    assert stable["reason"] == "invented_stable_p99"
    assert stable["stable_p99"] is False
    stable_words = classify_batch({"conclusion": "stable p99"})
    assert stable_words["reason"] == "invented_stable_p99"
    bare = classify_batch({"note": "稳定 p99"})
    assert bare["reason"] == "invented_stable_p99"
    denial = classify_batch({"conclusion": "不能证明GPU饱和能力或稳定p99。"})
    assert denial["verdict"] == "small_sample_not_fleet"
    assert denial["gpu_saturated"] is False
    assert denial["stable_p99"] is False


def test_not_reproduced_and_unexecuted_acceptance_invent_nothing():
    absent = classify_batch({"scheduled_acceptance_reproduced": False, "run_id": "rs11-miss"})
    assert absent["verdict"] == "not_reproduced"
    assert absent["reason"] == "scheduled_acceptance_not_reproduced"
    assert absent["soft_ok"] is True
    assert absent["p99"] is None
    assert absent["c1000_passed"] is False
    assert absent["gpu_saturated"] is False
    assert absent["scheduled_acceptance_status"] == "scheduled_acceptance_pending"
    assert absent["acceptance"] == "not_yet_accepted"
    assert "rs11-miss" not in json.dumps(absent)
    smuggled = classify_batch({"reproduced": False, "p99": "8"})
    assert smuggled["reason"] == "invented_p99"
    assert smuggled["p99"] is None
    assert smuggled["verdict"] == "rejected"
    measured = classify_batch({"scheduled_acceptance_measured": True, "p99_ms": "4"})
    assert measured["reason"] == "invented_p99"
    assert measured["p99_ms"] is None
    flag = classify_batch({"acceptance_executed": True})
    assert flag["reason"] == "acceptance_not_executed"
    assert flag["soft_ok"] is False
    assert flag["c1000_passed"] is False
    assert flag["p99"] is None
    assert flag["live_high_concurrency_fleet_run"] is False


def test_history_anchors_match_and_published_files_stay_put(report):
    before = {path: path.read_bytes() for path in PUBLISHED_FILES}
    again = build_report()
    after = {path: path.read_bytes() for path in before}
    assert before == after
    assert report["history"]["sources_match_published_case"] is True
    assert report["history"]["missing_anchors"] == []
    assert report["history_rewritten"] is False
    assert again["batch"]["verdict"] == "small_sample_not_fleet"
    comparison = COMPARISON.read_text(encoding="utf-8")
    assert "高并发、长稳态、尾延迟" in comparison
    assert ROW in comparison
    assert STILL_MISSING in comparison
    assert "C1000 已通过" not in comparison
    results = RESULTS.read_text(encoding="utf-8")
    assert "此次未运行与任务无关的 C1000 实时校准" in results
    assert "不据小样本给引擎或工具排性能名次" in results


def test_missing_anchor_does_not_invent_a_pass_or_a_p99():
    texts = {name: path.read_text(encoding="utf-8") for name, path in {
        "comparison": COMPARISON,
        "results": RESULTS,
        "readme": README,
        "sglang": SGLANG,
        "vllm": VLLM,
        "natural_eos": NATURAL_EOS,
    }.items()}
    texts["comparison"] = texts["comparison"].replace("高并发、长稳态、尾延迟", "")
    report = build_report(texts=texts)
    assert report["history"]["sources_match_published_case"] is False
    assert any(item.startswith("comparison:") for item in report["history"]["missing_anchors"])
    assert report["batch"]["verdict"] == "small_sample_not_fleet"
    assert report["c1000_passed"] is False
    assert report["p99"] is None
    assert report["ranked"] is False
    assert report["card_failed"] is False
    assert report["batch_facts"]["shape"] == "C1/C4×16×2"
    assert report["batch_facts"]["requests_per_group"] == 16


def test_closed_cards_fleet_formula_and_protocol_error_do_not_close_the_card():
    ignored = classify_batch({"closed_cards": ["RS-1", "RS-3", "RS-9", "RS-10"]})
    assert ignored["verdict"] == "small_sample_not_fleet"
    assert ignored["closed_cards_ignored"] == ["RS-1", "RS-3", "RS-9", "RS-10"]
    assert ignored["not_closed_by"] == list(NOT_CLOSED_BY)
    assert ignored["c1000_passed"] is False
    fleet = classify_batch({"fleet_claim": True, "c1000_passed": True, "p99": "1"})
    assert fleet["reason"] == "fleet_claim_refused"
    assert fleet["fleet_claim"] is False
    assert fleet["c1000_passed"] is False
    assert fleet["p99"] is None
    formula = classify_batch({"change_formula": True, "p99_ms": "5"})
    assert formula["reason"] == "formula_change_out"
    assert formula["formula_changed"] is False
    assert formula["p99_ms"] is None
    protocol = classify_batch({"loosen_protocol_error": True, "stable_p99": True})
    assert protocol["reason"] == "protocol_error_out"
    assert protocol["stable_p99"] is False
    dig = classify_batch({"reopen_dig": True})
    assert dig["reason"] == "dig_hold"
    shrink = classify_batch({"shrink_core": True})
    assert shrink["reason"] == "soft_core_shrink_out"
    assert shrink["c1000_passed"] is False


def test_a_rejected_reverify_does_not_replace_the_published_label():
    report = build_report(reverify={
        "extrapolate": True,
        "c1000_passed": True,
        "p99_ms": "12.5",
        "stable_p99": True,
        "gpu_saturated": True,
    })
    assert report["reverify"]["reason"] == "small_sample_extrapolation_forbidden"
    assert report["reverify"]["p99_ms"] is None
    assert "12.5" not in json.dumps(report["reverify"])
    assert report["reverify_accepted"] is False
    assert report["batch"]["verdict"] == "small_sample_not_fleet"
    assert report["c1000_passed"] is False
    assert report["gpu_saturated"] is False
    assert report["stable_p99"] is False
    assert report["p99"] is None
    assert report["ranked"] is False
    assert report["card_failed"] is False
    assert report["formula_changed"] is False
    assert report["history_rewritten"] is False
    assert report["batch_facts"]["scheduled_acceptance_status"] == "scheduled_acceptance_pending"


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_invents_nothing_and_a_live_port_starts_no_fleet():
    down = build_report(base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"]["mode"] == "offline"
    assert down["service"]["reason"] == "service_down"
    assert down["service"]["live_high_concurrency_fleet_run"] is False
    assert down["service"]["p99"] is None
    assert down["service"]["p99_ms"] is None
    assert down["service"]["c1000_passed"] is False
    assert down["service"]["gpu_saturated"] is False
    assert down["service"]["stable_p99"] is False
    assert down["service"]["ranked"] is False
    assert down["service"]["invented_metrics"] is False
    assert down["service"]["new_run_id"] is None
    assert down["service"]["soft_ok"] is True
    assert down["service"]["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert down["service"]["scheduled_acceptance_status"] == "scheduled_acceptance_pending"
    assert down["card_failed"] is False
    assert down["batch"]["verdict"] == "small_sample_not_fleet"
    up = build_report(base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["reason"] == "live_contrast_not_executed"
    assert up["service"]["live_high_concurrency_fleet_run"] is False
    assert up["service"]["new_run_id"] is None
    assert up["service"]["p99"] is None
    assert up["service"]["c1000_passed"] is False
    assert up["live_high_concurrency_fleet_run"] is False
    idle = build_report()
    assert idle["service"]["mode"] == "offline"
    assert idle["service"]["reason"] == "no_service_requested"
    assert idle["service"]["invented_metrics"] is False


def test_report_cites_the_locked_sources_and_stays_outside_core(report):
    citations = report["citations"]
    assert citations["tip"] == TIP == "26cfc87866c68aaf0d750c4b033c8b7178be7448"
    assert citations["parent"] == PARENT == "b8825c850ca8a8cbedb569dd06d878216de4c72d"
    assert citations["tip_pr"] == "#108"
    assert citations["parent_pr"] == "#106"
    assert citations["wave"] == "Wave-2 Eng order 5th"
    assert citations["notion"].endswith("40891aaf20ca817caea4cd2e84998147")
    assert citations["lock"].endswith("ac-lock-2026-10-29-rs11-concurrency-steady-tail.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["gather"] == (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/README.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/natural_eos_control_results.md",
    )
    assert report["card"] == CARD == "RS-11"
    assert report["clear"] == CLEAR == "concurrency_steady_tail"
    assert report["clear_means"] == CLEAR_MEANS == "scheduled same-condition acceptance honesty"
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert report["clear_does_not_mean"] == "small-sample=C1000/p99 or invent rankings"
    assert list(report["clear_forbids"]) == list(CLEAR_FORBIDS)
    assert report["not_closed_by"] == ["RS-1", "RS-3", "RS-9", "RS-10"]
    assert report["formula_changed"] is False
    assert report["fleet_claim"] is False
    assert report["out_of_scope"] == [
        "homepage", "dig", "#91", "RS-2", "RS-6", "embedding/rerank", "RS-12",
        "soft-core shrink", "formula change", "ProtocolError loosen",
    ]
    module = ROOT / "benchmarks/concurrency_steady_tail.py"
    assert "perf_benchmark" not in module.parts
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "client_saturation" not in text
    assert "urlopen(" not in text.split("def service_probe", 1)[0]


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert "concurrency_steady_tail" in document
        assert "scheduled same-condition acceptance honesty" in document
        assert "small-sample=C1000/p99 or invent rankings" in document
        assert KEPT_PHRASE in document
        assert STILL_MISSING in document
        assert "40891aaf20ca817caea4cd2e84998147" in document
        assert "small_sample_not_fleet" in document
        assert "scheduled_acceptance_pending" in document
        assert "not_yet_accepted" in document
    assert "Eng order 5th" in lock
    assert "b8825c850ca8a8cbedb569dd06d878216de4c72d" in lock
    assert "does not merge" in lock
    assert "C1000 已通过" not in narrative
    assert "## RS-1 — cross-tool TTFT" in mapped
    assert "## RS-3 — one AISBench wait" in mapped
    assert "## RS-9 — Observation depth / DCP profiling / overhead contrast" in mapped
    assert "## RS-10 — AgentX full graph and continuous replay" in mapped
    assert "## RS-11 — high concurrency, long steady state, and tail latency" in mapped
    assert "RS-1, RS-3, RS-9, and RS-10 being done does not close RS-11" in mapped
    assert "RS-1, RS-3, and RS-9 being done does not close RS-10" in mapped
    footer = (
        "Not in this file: dig, homepage, #91, RS-2, RS-4, RS-5, RS-6, RS-7, RS-8, "
        "RS-12, embedding/rerank."
    )
    assert footer in mapped
    assert "RS-11, RS-12" not in mapped
    assert ROW in COMPARISON.read_text(encoding="utf-8")
