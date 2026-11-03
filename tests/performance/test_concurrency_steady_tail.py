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
    COMPARISON_LINE_SENTENCE,
    CONCURRENCY_CAPS,
    CONCURRENCY_LABELS,
    FORMAL_CLEAR,
    FORMAL_CLEAR_DOES_NOT_MEAN,
    FORMAL_CLEAR_MEANS,
    FORMAL_INEQUALITIES,
    FORMAL_LOCK,
    FORMAL_NOTION,
    FORMAL_TIP,
    FORMAL_TIP_SHA,
    KEPT_PHRASE,
    NOT_CLOSED_BY,
    OPEN_ROW,
    PARENT,
    PREFERRED_IMAGE,
    REPEATS,
    REQUESTS_PER_GROUP,
    RESULTS_HONESTY,
    SOT_IMAGES,
    STILL_MISSING,
    TIP,
    assess_formal_tail,
    build_formal_report,
    build_report,
    classify_batch,
    main,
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
        "embedding/rerank."
    )
    assert footer in mapped
    assert "RS-11, RS-12" not in mapped
    assert ROW in COMPARISON.read_text(encoding="utf-8")
    assert "W3-7 不在这页" in NARRATIVE.read_text(encoding="utf-8")
    assert "concurrency-steady-tail-live-2026-11-03.md" in NARRATIVE.read_text(encoding="utf-8")


def _live_capture(**overrides):
    capture = {
        "source": "live",
        "run_id": "run-w3-steady-tail-001",
        "image": PREFERRED_IMAGE,
        "host": "windows_docker",
        "engine": "sglang",
    }
    capture.update(overrides)
    return capture


def _booked(**overrides):
    capture = _live_capture(
        eng_qa_booked_idle_machine=True,
        appointment_recorded=True,
        same_condition=True,
        fixed_idle_load_machine=True,
    )
    capture.update(overrides)
    return capture


def test_formal_default_does_not_launch_or_rewrite_the_small_sample():
    before = {path: path.read_bytes() for path in PUBLISHED_FILES}
    report = build_formal_report(None)
    assert {path: path.read_bytes() for path in before} == before
    assert report["clear"] == FORMAL_CLEAR == "concurrency_steady_tail_live"
    assert report["card"] == "W3-7"
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["formal_done"] is False
    assert report["live_remeasure_recorded"] is False
    assert report["run_id"] is None
    assert report["acceptance"] == "not_yet_accepted"
    assert report["c1000_passed"] is False
    assert report["gpu_saturated"] is False
    assert report["stable_p99"] is False
    assert report["p99"] is None
    assert report["ranked"] is False
    assert report["history_rewritten"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["soft_ok_is_formal"] is False
    assert report["rs11_soft_ok_redone"] is False
    assert report["pr109_redone"] is False
    assert report["dig_hold"] is True
    assert report["w3_4_reopened"] is False
    assert report["w3_5_reopened"] is False
    assert report["w3_6_reopened"] is False
    assert report["eng_prefers_live"] is True
    assert report["tip"] == FORMAL_TIP == "38e9f3bb"
    assert report["tip_sha"] == FORMAL_TIP_SHA
    assert report["lock_sha256"] is None
    assert report["lock_sha256_known"] is False
    assert report["lock"] == FORMAL_LOCK
    assert report["notion"] == FORMAL_NOTION
    assert tuple(report["inequalities"]) == FORMAL_INEQUALITIES
    assert report["clear_means"] == FORMAL_CLEAR_MEANS
    assert report["clear_does_not_mean"] == FORMAL_CLEAR_DOES_NOT_MEAN
    assert "Soft-OK #109 / RS-11 observe-only reuse alone" in report["clear_does_not_mean"]
    batch = report["historical_batch"]
    assert batch["shape"] == "C1/C4×16×2"
    assert batch["requests_per_group"] == 16
    assert batch["repeats"] == 2
    assert batch["concurrency_caps"] == [1, 4]
    assert batch["c1000_passed"] is False
    assert batch["p99"] is None
    assert batch["soft_ok_label"] == "small_sample_not_fleet"
    assert batch["scheduled_acceptance_status"] == "scheduled_acceptance_pending"
    assert batch["acceptance"] == "not_yet_accepted"
    assert batch["rewritten"] is False
    assert batch["counts_as_formal"] is False
    assert batch["pr"] == "#109"
    assert batch["clear"] == "concurrency_steady_tail"
    assert batch["role"] == "published_history_not_this_remeasure"
    assert report["history"]["sources_match_published_case"] is True
    line = report["comparison_line_171"]
    assert line["line"] == 171
    assert line["sentence"] == COMPARISON_LINE_SENTENCE
    assert line["present_on_line"] is True
    assert line["open_row"] == OPEN_ROW
    assert line["open_row_present"] is True
    assert report["results_honesty_present"] is True
    assert report["citations"]["open_row"] == OPEN_ROW
    assert report["citations"]["comparison_line"] == 171
    assert report["citations"]["rs11_role"] == "prior_soft_ok_history_only"
    assert report["citations"]["rs11_pr"] == "#109"
    assert report["citations"]["tip_parent_pr"] == "#129"
    assert report["citations"]["results_honesty"] == list(RESULTS_HONESTY)
    assert report["citations"]["kept_phrase"] == KEPT_PHRASE
    assert report["preferred_image"] == PREFERRED_IMAGE
    assert report["preferred_image"].endswith("lmsysorg/sglang:latest")
    assert report["image_order"] == list(SOT_IMAGES)
    assert report["image_order"][1].endswith("vllm/vllm-openai:latest")
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["kind"] == "windows_docker"
    assert report["required_host"]["provider"] == "xuanyuan"
    assert report["required_host"]["formal_done"] is False
    assert report["recipe"]["launches"] is False
    assert report["recipe"]["formal_done_granted_here"] is False
    assert report["recipe"]["dated"] == "2026-11-03"
    assert "service" not in report
    comparison = COMPARISON.read_text(encoding="utf-8").splitlines()
    assert COMPARISON_LINE_SENTENCE in comparison[170]
    assert OPEN_ROW in COMPARISON.read_text(encoding="utf-8")


def test_live_run_id_records_a_pending_residual_without_closing_formal():
    report = build_formal_report(_live_capture())
    assert report["outcome"] == "scheduled_acceptance_pending"
    assert report["live_remeasure_recorded"] is True
    assert report["formal_done"] is False
    assert report["acceptance"] == "not_yet_accepted"
    assert report["run_id"] == "run-w3-steady-tail-001"
    assert report["c1000_passed"] is False
    assert report["gpu_saturated"] is False
    assert report["stable_p99"] is False
    assert report["p99"] is None
    assert report["ranked"] is False
    assert report["high_concurrency_acceptance"] is False
    assert report["shape"] == "C1/C4×16×2"
    assert report["historical_batch"]["rewritten"] is False
    assert report["historical_batch"]["counts_as_formal"] is False
    assert report["historical_batch"]["p99"] is None
    assert report["required_host"]["executed"] is True
    assert report["required_host"]["formal_done"] is False
    assert report["image"] == PREFERRED_IMAGE
    assert report["engine"] == "sglang"
    assert report["soft_ok_closes_formal"] is False
    assert report["eng_accepted_residual"] is False
    named = build_formal_report(_live_capture(
        residual="small_sample_not_fleet",
        eng_accepts_soft_ok_formal=True,
        image=SOT_IMAGES[1],
        engine="vllm",
        run_id="run-eng-steady-tail",
        eng_named_run_id=True,
    ))
    assert named["outcome"] == "small_sample_not_fleet"
    assert named["live_remeasure_recorded"] is True
    assert named["formal_done"] is False
    assert named["eng_accepts_soft_ok_formal"] is True
    assert named["eng_accepted_residual"] is True
    assert named["soft_ok_closes_formal"] is False
    assert named["run_id"] == "run-eng-steady-tail"
    assert named["image"] == SOT_IMAGES[1]
    assert named["c1000_passed"] is False
    assert named["p99"] is None
    missed = build_formal_report(_live_capture(residual="not_reproduced", reproduced=False))
    assert missed["outcome"] == "not_reproduced"
    assert missed["live_remeasure_recorded"] is True
    assert missed["formal_done"] is False
    assert missed["p99"] is None
    assert missed["c1000_passed"] is False
    honest = build_formal_report(_live_capture(
        conclusion="不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论",
    ))
    assert honest["outcome"] == "scheduled_acceptance_pending"
    assert honest["live_remeasure_recorded"] is True
    assert honest["c1000_passed"] is False
    assert honest["gpu_saturated"] is False
    assert honest["stable_p99"] is False


def test_booked_idle_machine_is_provenance_and_not_a_c1000_pass():
    booked = build_formal_report(_booked(measured=True))
    assert booked["live_remeasure_recorded"] is True
    assert booked["formal_done"] is False
    assert booked["eng_qa_booked_idle_machine"] is True
    assert booked["booked_idle_machine_is_not_a_pass"] is True
    assert booked["c1000_pass_recorded"] is False
    assert booked["c1000_passed"] is False
    assert booked["attempt_measured"] is True
    assert booked["p99"] is None
    assert booked["acceptance"] == "not_yet_accepted"
    partial = assess_formal_tail(_live_capture(eng_qa_booked_idle_machine=True))
    assert partial["reason"] == "booked_idle_machine_unproven"
    assert partial["eng_qa_booked_idle_machine"] is False
    assert partial["live_remeasure_recorded"] is False
    assert partial["run_id"] is None
    passed = assess_formal_tail(_booked(c1000_passed=True))
    assert passed["reason"] == "invented_c1000"
    assert passed["c1000_passed"] is False
    assert passed["eng_qa_booked_idle_machine"] is False
    assert passed["live_remeasure_recorded"] is False
    assert passed["p99"] is None


def test_small_sample_claims_are_dropped_and_do_not_rank():
    extrapolated = assess_formal_tail(_live_capture(
        extrapolate=True, p99_ms="12.5", c1000_passed=True,
    ))
    assert extrapolated["reason"] == "small_sample_extrapolation_forbidden"
    assert extrapolated["p99"] is None
    assert extrapolated["p99_ms"] is None
    assert extrapolated["c1000_passed"] is False
    assert "12.5" not in json.dumps(extrapolated)
    shape = assess_formal_tail(_live_capture(concurrency=1000, p99="9"))
    assert shape["reason"] == "small_sample_extrapolation_forbidden"
    assert shape["p99"] is None
    assert shape["concurrency_caps"] == [1, 4]
    assert shape["requests_per_group"] == 16
    total = assess_formal_tail(_live_capture(treat_planned_total_as_concurrency=True))
    assert total["reason"] == "small_sample_extrapolation_forbidden"
    relabel = assess_formal_tail(_live_capture(concurrency_labels=["C1000"], repeats=30))
    assert relabel["reason"] == "small_sample_extrapolation_forbidden"
    assert relabel["repeats"] == 2
    fleet = assess_formal_tail(_live_capture(fleet_claim=True, c1000_passed=True, p99="1"))
    assert fleet["reason"] == "fleet_claim_refused"
    assert fleet["c1000_passed"] is False
    assert fleet["p99"] is None
    number = assess_formal_tail(_live_capture(p99_ms=12.5, ttft_p99="3.25"))
    assert number["reason"] == "invented_p99"
    assert number["ranked"] is False
    dumped = json.dumps(number)
    assert "12.5" not in dumped
    assert "3.25" not in dumped
    rank = assess_formal_tail(_live_capture(note="p99 ranking", winner="ours"))
    assert rank["reason"] == "invented_p99"
    assert "ours" not in json.dumps(rank)
    gpu = assess_formal_tail(_live_capture(gpu_saturated=True, p99_ms="1"))
    assert gpu["reason"] == "invented_gpu_saturation"
    assert gpu["gpu_saturated"] is False
    assert gpu["p99_ms"] is None
    stable = assess_formal_tail(_live_capture(stable_p99=True))
    assert stable["reason"] == "invented_stable_p99"
    assert stable["stable_p99"] is False
    granted = assess_formal_tail(_live_capture(high_concurrency_acceptance=True))
    assert granted["reason"] == "acceptance_not_granted"
    assert granted["high_concurrency_acceptance"] is False
    accepted = assess_formal_tail(_live_capture(acceptance="accepted"))
    assert accepted["reason"] == "acceptance_not_granted"
    assert accepted["acceptance"] == "not_yet_accepted"
    denial = assess_formal_tail(_live_capture(conclusion="不能证明GPU饱和能力或稳定p99。"))
    assert denial["outcome"] == "scheduled_acceptance_pending"
    assert denial["live_remeasure_recorded"] is True
    assert denial["gpu_saturated"] is False
    assert denial["stable_p99"] is False


def test_rs11_history_and_scope_are_refused():
    rs11 = assess_formal_tail(_live_capture(source="rs11_soft_ok"))
    assert rs11["reason"] == "rs11_soft_ok_is_not_formal_remeasure"
    assert rs11["rs11_soft_ok_redone"] is False
    assert rs11["live_remeasure_recorded"] is False
    assert rs11["formal_done"] is False
    pr109 = assess_formal_tail({"claim_basis": "#109", "run_id": "run-w3-reused"})
    assert pr109["reason"] == "rs11_soft_ok_is_not_formal_remeasure"
    assert pr109["pr109_redone"] is False
    observe = assess_formal_tail({"source": "concurrency_steady_tail"})
    assert observe["reason"] == "rs11_soft_ok_is_not_formal_remeasure"
    done = assess_formal_tail(_live_capture(formal_done=True))
    assert done["reason"] == "formal_done_refused"
    assert done["formal_done"] is False
    assert done["run_id"] is None
    phrase = assess_formal_tail({"historical_kept_phrase": "本次已是 C1000"})
    assert phrase["reason"] == "history_stays"
    assert phrase["history_rewritten"] is False
    shape = assess_formal_tail({"historical_shape": "C1000"})
    assert shape["reason"] == "history_stays"
    assert shape["shape"] == "C1/C4×16×2"
    tables = assess_formal_tail({"rewrite_2026_10_28": True, "historical_p99": "12"})
    assert tables["reason"] == "history_stays"
    assert tables["p99"] is None
    proof = assess_formal_tail({"soft_ok_109_is_formal_proof": True})
    assert proof["reason"] == "history_stays"
    assert assess_formal_tail({"source": "w3-6"})["reason"] == "out_of_scope"
    assert assess_formal_tail({"source": "w3-5"})["reason"] == "out_of_scope"
    assert assess_formal_tail({"source": "w3-4"})["reason"] == "out_of_scope"
    assert assess_formal_tail({"source": "dig"})["reason"] == "out_of_scope"
    assert assess_formal_tail({"source": "#116"})["reason"] == "out_of_scope"
    assert assess_formal_tail({"source": "weekly_deltas"})["reason"] == "out_of_scope"
    assert assess_formal_tail({"reopen_w3_6": True})["reason"] == "out_of_scope"
    assert assess_formal_tail({"reopen_dig": True})["reason"] == "out_of_scope"
    assert assess_formal_tail({"change_formula": True})["reason"] == "out_of_scope"
    pushed = assess_formal_tail({"push_researchy": True, "push_qa": True})
    assert pushed["reason"] == "local_only_tree"
    assert pushed["live_remeasure_recorded"] is False


def test_soft_ok_paths_do_not_close_formal_or_invent_a_run():
    blocked = assess_formal_tail({
        "soft_ok": "blocked_on_host",
        "eng_accepts_soft_ok_formal": True,
        "run_id": "run-w3-should-not-stick",
        "source": "live",
        "p99_ms": "12.5",
    })
    assert blocked["reason"] == "invented_p99"
    assert blocked["formal_done"] is False
    assert blocked["live_remeasure_recorded"] is False
    assert blocked["run_id"] is None
    assert blocked["p99_ms"] is None
    assert "12.5" not in json.dumps(blocked)
    bare = assess_formal_tail({
        "soft_ok": "blocked_on_host",
        "eng_accepts_soft_ok_formal": True,
        "source": "live",
        "run_id": "run-w3-blocked",
        "image": PREFERRED_IMAGE,
        "host": "windows_docker",
    })
    assert bare["outcome"] == "blocked_on_host"
    assert bare["formal_done"] is False
    assert bare["soft_ok_closes_formal"] is False
    assert bare["blocked_on_host_closes_formal"] is False
    assert bare["eng_accepts_soft_ok_formal"] is True
    assert bare["live_remeasure_recorded"] is False
    assert bare["run_id"] is None
    assert bare["c1000_passed"] is False
    missing = assess_formal_tail({"soft_ok": "host_unavailable"})
    assert missing["reason"] == "host_unavailable_requires_probe"
    probed = assess_formal_tail({
        "soft_ok": "host_unavailable",
        "probed_at": "2026-11-03T05:10:00+08:00",
        "target": "windows-docker",
        "probe_result": "connection refused",
    })
    assert probed["outcome"] == "host_unavailable"
    assert probed["probe"]["target"] == "windows-docker"
    assert probed["run_id"] is None
    assert probed["formal_done"] is False
    assert probed["live_remeasure_recorded"] is False
    no_host = assess_formal_tail({
        "soft_ok": "no_host_requested",
        "outcome": "host_unavailable",
        "eng_accepts_soft_ok_formal": True,
        "probed_at": "2026-11-03T05:10:00+08:00",
        "target": "windows-docker",
        "probe_result": "connection refused",
        "run_id": "run-w3-no-host",
    })
    assert no_host["outcome"] == "no_host_requested"
    assert no_host["outcome"] != "host_unavailable"
    assert "probe" not in no_host
    assert no_host["no_host_requested_is_formal"] is False
    assert no_host["no_host_requested_is_host_unavailable"] is False
    assert no_host["eng_accepts_soft_ok_formal"] is True
    assert no_host["soft_ok_closes_formal"] is False
    assert no_host["run_id"] is None
    assert no_host["formal_done"] is False
    offline = assess_formal_tail({"soft_ok": "not_reproduced", "run_id": "run-w3-offline"})
    assert offline["reason"] == "not_reproduced_requires_live_provenance"
    assert offline["run_id"] is None
    assert offline["live_remeasure_recorded"] is False
    residual = assess_formal_tail({
        "soft_ok": "small_sample_not_fleet",
        "eng_accepted_residual": True,
    })
    assert residual["reason"] == "residual_requires_live_provenance"
    assert residual["live_remeasure_recorded"] is False
    assert residual["formal_done"] is False
    down = assess_formal_tail({"soft_ok": "service_down"})
    assert down["outcome"] == "service_down"
    assert down["run_id"] is None
    assert down["formal_done"] is False
    assert down["p99"] is None


def test_live_provenance_run_id_image_and_host_are_checked():
    assert assess_formal_tail(
        _live_capture(run_id="concurrency_steady_tail")
    )["reason"] == "new_formal_run_id_required"
    assert assess_formal_tail(
        _live_capture(run_id="run-rs11-again")
    )["reason"] == "new_formal_run_id_required"
    assert assess_formal_tail(
        _live_capture(run_id="#109")
    )["reason"] == "new_formal_run_id_required"
    assert assess_formal_tail(
        _live_capture(run_id="run-eng-steady")
    )["reason"] == "new_formal_run_id_required"
    assert assess_formal_tail(
        _live_capture(image="lmsysorg/sglang:latest")
    )["reason"] == "image_not_sot"
    assert assess_formal_tail(
        _live_capture(host="linux_ci")
    )["reason"] == "host_provenance_missing"
    host = assess_formal_tail(_live_capture(host={"kind": "windows_docker"}))
    assert host["host"] == "windows_docker"
    assert host["live_remeasure_recorded"] is True
    assert host["formal_done"] is False
    smuggled = assess_formal_tail({
        "p99_ms": "99",
        "c1000_passed": True,
        "concurrency": 1000,
    })
    assert smuggled["reason"] == "small_sample_extrapolation_forbidden"
    assert smuggled["p99_ms"] is None
    assert smuggled["c1000_passed"] is False
    assert smuggled["run_id"] is None


def test_formal_cli_writes_a_claim_and_refuses_local_only_paths(tmp_path, capsys):
    main(["--formal"])
    printed = json.loads(capsys.readouterr().out)
    assert printed["clear"] == "concurrency_steady_tail_live"
    assert printed["outcome"] == "live_contrast_not_executed"
    assert printed["formal_done"] is False
    assert printed["live_remeasure_recorded"] is False
    assert printed["run_id"] is None
    assert printed["historical_batch"]["shape"] == "C1/C4×16×2"
    assert printed["historical_batch"]["counts_as_formal"] is False
    assert printed["comparison_line_171"]["present_on_line"] is True
    assert printed["p99"] is None
    capture = tmp_path / "capture.json"
    capture.write_text(json.dumps(_live_capture()), encoding="utf-8")
    output = tmp_path / "nested" / "formal-steady.json"
    main(["--formal", "--capture", str(capture), "--output", str(output)])
    stored = json.loads(output.read_text(encoding="utf-8"))
    summary = json.loads(capsys.readouterr().out)
    assert stored["outcome"] == "scheduled_acceptance_pending"
    assert stored["formal_done"] is False
    assert stored["live_remeasure_recorded"] is True
    assert summary["run_id"] == "run-w3-steady-tail-001"
    assert summary["history_rewritten"] is False
    assert summary["c1000_passed"] is False
    assert summary["p99"] is None
    with pytest.raises(SystemExit, match="2026-10-28"):
        main(["--formal", "--output", str(VALIDATION / "formal-steady.json")])
    with pytest.raises(SystemExit, match="researchy"):
        main(["--formal", "--output", str(ROOT / "researchy" / "formal-steady.json")])
    with pytest.raises(SystemExit, match="qa evidence"):
        main(["--formal", "--output", str(ROOT / "qa" / "formal-steady.json")])
    with pytest.raises(SystemExit, match="qa-artifacts"):
        main(["--formal", "--output", str(ROOT / "qa-artifacts" / "formal-steady.json")])
    with pytest.raises(SystemExit, match="harness"):
        main([
            "--formal",
            "--output",
            str(ROOT / "third_party" / "agentx-harness" / "formal-steady.json"),
        ])
    with pytest.raises(SystemExit, match="does not probe"):
        main(["--formal", "--base-url", "http://127.0.0.1:30000"])
    with pytest.raises(SystemExit, match="--formal"):
        main(["--capture", str(capture)])


def test_default_cli_stays_on_the_rs11_label(capsys):
    main([])
    report = json.loads(capsys.readouterr().out)
    assert report["clear"] == "concurrency_steady_tail"
    assert report["card"] == "RS-11"
    assert report["batch"]["verdict"] == "small_sample_not_fleet"
    assert report["c1000_passed"] is False
    assert report["p99"] is None
    assert "historical_batch" not in report


def test_formal_narrative_cites_the_lock_and_does_not_invent_a_live_run():
    narrative = (ROOT / "docs/research/concurrency-steady-tail-live-2026-11-03.md").read_text(
        encoding="utf-8",
    )
    assert FORMAL_TIP_SHA in narrative
    assert FORMAL_CLEAR in narrative
    assert FORMAL_LOCK in narrative
    assert "40991aaf20ca819bb9e9c407c4a436c1" in narrative
    assert "不写 sha256" in narrative
    assert "docker.xuanyuan.run/lmsysorg/sglang:latest" in narrative
    assert "docker.xuanyuan.run/vllm/vllm-openai:latest" in narrative
    assert OPEN_ROW in narrative
    assert COMPARISON_LINE_SENTENCE in narrative
    assert "第 171 行" in narrative
    assert "样本量适合验证互操作及计算事实，不足以建立稳定性能排名" in narrative
    assert "#109" in narrative
    assert "prior Soft-OK" not in narrative or "已发表 Soft-OK" in narrative
    assert "live_remeasure_recorded" in narrative
    assert "没有新的 Formal run id" in narrative
    assert "本环境没有跑 Windows Docker" in narrative
    assert "formal_done" in narrative
    assert "dig HOLD" in narrative
    prior = NARRATIVE.read_text(encoding="utf-8")
    assert "W3-7 不在这页" in prior
    assert "concurrency_steady_tail" in prior
    assert "C1000 已通过" not in prior
