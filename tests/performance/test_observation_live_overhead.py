"""LR-2: a live same-condition Observation on/off overhead, not RS-9 labels."""

import json
from pathlib import Path

import pytest

from benchmarks.observation_dcp_overhead import (
    CARD as RS9_CARD,
    CLEAR as RS9_CLEAR,
    KEPT_PHRASE,
    PUBLISHED_RUN_IDS,
    build_report as rs9_build_report,
)
from benchmarks.observation_live_overhead import (
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    TIP,
    WAVE,
    build_report,
    main,
    record_live_overhead,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
FINDINGS = VALIDATION / "sglang_observation_cache_findings.md"
OBSERVATION = VALIDATION / "observation.md"
SGLANG = VALIDATION / "sglang_seven_tool_results.md"
VLLM = VALIDATION / "vllm_seven_tool_results.md"
LOCK = ROOT / "researchy/ac-lock-2026-10-30-lr2-obs-overhead.md"
NARRATIVE = ROOT / "docs/research/observation-live-overhead-2026-10-30.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
RS9_LOCK = ROOT / "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md"
RS9_MODULE = ROOT / "benchmarks/observation_dcp_overhead.py"
OPEN_ROW = "Observation 深度与开销"
OPEN_EVIDENCE = "两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持"
OPEN_MISSING = "需要支持 profiling 的环境；监控开/关同条件性能对照尚未验收"


def _side(run_id, observation, server_collection, value):
    return {
        "run_id": run_id,
        "observation": observation,
        "server_collection": server_collection,
        "value": value,
    }


def _live(**overrides):
    capture = {
        "source": "live",
        "condition_id": "cond-1",
        "engine": "sglang",
        "model": "Qwen3.5-4B",
        "workload_id": "random-16",
        "concurrency": 1,
        "metric": "e2e_s",
        "on": _side("run-live-on", "on", "on", "12.5"),
        "off": _side("run-live-off", "off", "off", "11"),
    }
    capture.update(overrides)
    return capture


@pytest.fixture(scope="module")
def comparison_text():
    return COMPARISON.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def report(comparison_text):
    return build_report(comparison_text)


def test_default_report_is_blocked_on_host_and_measures_nothing(report):
    assert report["card"] == CARD == "LR-2"
    assert report["wave"] == WAVE == "W3-2"
    assert report["tip"] == TIP == "9c42871c99cf1050087ef9ed73ff84684ad323ae"
    assert report["clear"] == CLEAR == "obs_on_off_overhead"
    assert report["clear_means"] == CLEAR_MEANS
    assert CLEAR_MEANS == (
        "same-condition Observation on/off overhead number or honest blocked_on_host"
    )
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert CLEAR_DOES_NOT_MEAN == (
        "overhead is zero; DCP works on WSL; redo of RS-9 Soft-OK"
    )
    assert report["outcome"] == "blocked_on_host"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["soft_ok"] is True
    assert report["soft_ok_label"] == "blocked_on_host"
    assert report["overhead"] is None
    assert report["overhead_s"] is None
    assert report["zero_overhead"] is False
    assert report["dcp_works_on_wsl"] is False
    assert report["rs9_soft_ok_redone"] is False
    assert report["rs9_clear"] == "dcp_capability_and_overhead"
    assert report["history_rewritten"] is False
    assert report["formula_changed"] is False
    assert report["link_up_is_overhead"] is False
    assert report["published_link_is_live_overhead"] is False
    assert report["live"] is None
    assert report["live_observation_run"] is False
    assert report["dig_hold"] is True
    assert report["wave2_reopened"] is False
    assert report["cobalt_reopened"] is False
    assert report["scope"] == "LR-2/W3-2"
    assert report["gap_row_present"] is True
    assert report["kept_published_summary"] == KEPT_PHRASE
    assert report["not_closed_by"] == ["RS-9"]
    check = report["required_host"]
    assert check["role"] == "required_not_measured"
    assert check["executed"] is False
    assert check["measured"] is False
    assert check["overhead"] is None
    assert OPEN_MISSING in check["phrase"]
    assert report["service"]["mode"] == "blocked_on_host"
    assert report["service"]["label"] == "blocked_on_host"
    assert report["service"]["reason"] == "no_host_requested"
    assert report["service"]["soft_ok"] is True
    assert report["service"]["acceptance"] == "not_yet_accepted"
    assert report["service"]["overhead"] is None
    assert report["service"]["new_run_id"] is None
    assert report["service"]["live_observation_run"] is False


def test_citations_name_the_observation_row_and_the_gather(report):
    citations = report["citations"]
    assert citations["notion"].endswith("40991aaf20ca8155ad4ceccb17758ebc")
    assert citations["lock"].endswith("ac-lock-2026-10-30-lr2-obs-overhead.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["open_observation_row"] == OPEN_ROW
    assert citations["results"].endswith("RESULTS.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["gather"] == (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_observation_cache_findings.md",
        "benchmarks/real_serving_validation_2026_10_28/observation.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    )
    assert citations["rs9_lock"].endswith("ac-lock-2026-10-29-rs9-observation-dcp-overhead.md")
    assert citations["rs9_labeler"].endswith("observation_dcp_overhead.py")
    assert citations["narrative"].endswith("observation-live-overhead-2026-10-30.md")
    for path in (RESULTS, COMPARISON, FINDINGS, OBSERVATION, VLLM, SGLANG, MAP, RS9_LOCK):
        assert path.is_file()


def test_published_history_stays_and_is_not_a_measured_overhead(report, comparison_text):
    for literal in (
        OPEN_ROW,
        OPEN_EVIDENCE,
        OPEN_MISSING,
        "监控开/关同条件性能对照尚未验收",
        "未验证监控零开销",
    ):
        assert literal in comparison_text or literal in RESULTS.read_text(encoding="utf-8")
    assert "此测试验证链路可用，未验证监控零开销" in RESULTS.read_text(encoding="utf-8")
    assert "没有把监控通过解释成无性能开销" in RESULTS.read_text(encoding="utf-8")
    assert "不能用来证明 Observation 无性能开销" in OBSERVATION.read_text(encoding="utf-8")
    assert report["overhead"] is None
    assert report["published_link_is_live_overhead"] is False
    assert report["zero_overhead"] is False


def test_live_sides_record_the_on_minus_off_number():
    result = record_live_overhead(_live(
        formula_changed=True,
        zero_overhead=False,
        dcp_works_on_wsl=False,
        closed_cards=["RS-9"],
    ))
    assert result["verdict"] == "measured_same_condition"
    assert result["clear"] == "obs_on_off_overhead"
    assert result["capture_recorded"] is True
    assert result["measured"] is True
    assert result["same_condition"] is True
    assert result["measurement_source"] == "live_sides"
    assert result["overhead"] == "1.5"
    assert result["on_value"] == "12.5"
    assert result["off_value"] == "11"
    assert result["metric"] == "e2e_s"
    assert result["on_run_id"] == "run-live-on"
    assert result["off_run_id"] == "run-live-off"
    assert result["condition_id"] == "cond-1"
    assert result["zero_overhead"] is False
    assert result["dcp_works_on_wsl"] is False
    assert result["formula_changed"] is False
    assert result["rs9_soft_ok_redone"] is False
    assert result["not_closed_by"] == ["RS-9"]
    assert result["acceptance"] == "not_yet_accepted"
    assert result["history_rewritten"] is False


def test_a_measured_zero_delta_is_not_a_zero_overhead_claim():
    result = record_live_overhead(_live(
        on=_side("run-live-on", "on", "on", "11"),
        off=_side("run-live-off", "off", "off", "11"),
    ))
    assert result["verdict"] == "measured_same_condition"
    assert result["overhead"] == "0"
    assert result["zero_overhead"] is False
    assert result["dcp_works_on_wsl"] is False


def test_estimate_link_up_and_rs9_labels_are_not_measured():
    estimate = record_live_overhead(_live(source="estimate", declared_overhead="1.5"))
    assert estimate["verdict"] == "rejected"
    assert estimate["reason"] == "estimate_is_not_measured"
    assert estimate["overhead"] is None
    assert estimate["measured"] is False
    assert estimate["capture_recorded"] is False
    assert "on_value" not in estimate

    flagged = record_live_overhead(_live(estimated=True))
    assert flagged["reason"] == "estimate_is_not_measured"
    assert flagged["overhead"] is None

    linked = record_live_overhead(_live(source="published_link"))
    assert linked["reason"] == "link_up_is_not_overhead"
    assert linked["overhead"] is None
    assert linked["link_up_is_overhead"] is False

    rs9 = record_live_overhead(_live(source="rs9_soft_ok", clear="dcp_capability_and_overhead"))
    assert rs9["reason"] == "rs9_soft_ok_is_not_live_overhead"
    assert rs9["clear"] == "obs_on_off_overhead"
    assert rs9["rs9_soft_ok_redone"] is False
    assert rs9["overhead"] is None
    assert "on_value" not in rs9


def test_link_up_and_zero_and_dcp_claims_are_refused():
    linked = record_live_overhead(_live(link_up=True))
    assert linked["reason"] == "link_up_is_not_overhead"
    assert linked["overhead"] is None
    assert linked["zero_overhead"] is False

    claimed = record_live_overhead(_live(zero_overhead=True))
    assert claimed["reason"] == "zero_overhead_claim"
    assert claimed["zero_overhead"] is False
    assert claimed["overhead"] is None

    words = record_live_overhead(_live(conclusion="overhead is zero"))
    assert words["reason"] == "zero_overhead_claim"
    assert words["overhead"] is None

    dcp = record_live_overhead(_live(dcp_supported=True))
    assert dcp["reason"] == "dcp_claim_refused"
    assert dcp["dcp_works_on_wsl"] is False
    assert dcp["overhead"] is None

    profiling = record_live_overhead(_live(profiling_passed=True))
    assert profiling["reason"] == "dcp_claim_refused"
    assert profiling["dcp_works_on_wsl"] is False


def test_declared_overhead_cannot_override_the_side_difference():
    rejected = record_live_overhead(_live(declared_overhead="0"))
    assert rejected["verdict"] == "rejected"
    assert rejected["reason"] == "declared_overhead_disagrees"
    assert rejected["overhead"] is None
    assert rejected["measured"] is False

    seconds = record_live_overhead(_live(overhead_s="0"))
    assert seconds["reason"] == "declared_overhead_disagrees"
    assert seconds["overhead"] is None

    kept = record_live_overhead(_live(declared_overhead="1.5"))
    assert kept["verdict"] == "measured_same_condition"
    assert kept["overhead"] == "1.5"
    assert kept["measurement_source"] == "live_sides"
    assert kept["zero_overhead"] is False


@pytest.mark.parametrize("bad", [1.5, True, None, "not-a-number"])
def test_inexact_side_values_are_rejected(bad):
    result = record_live_overhead(_live(on=_side("run-live-on", "on", "on", bad)))
    assert result["verdict"] == "rejected"
    assert result["reason"] == "overhead_not_exact"
    assert result["overhead"] is None
    assert result["measured"] is False


@pytest.mark.parametrize("run_id", sorted(PUBLISHED_RUN_IDS))
def test_published_link_run_ids_are_not_a_live_contrast(run_id):
    result = record_live_overhead(_live(on=_side(run_id, "on", "on", "12.5")))
    assert result["reason"] == "published_run_is_not_live"
    assert result["overhead"] is None
    assert result["published_link_is_live_overhead"] is False


def test_both_sides_need_distinct_new_run_ids():
    same = record_live_overhead(_live(
        off=_side("run-live-on", "off", "off", "11"),
    ))
    assert same["reason"] == "distinct_run_ids_required"
    assert same["overhead"] is None
    blank = record_live_overhead(_live(off=_side("  ", "off", "off", "11")))
    assert blank["reason"] == "new_run_id_required"
    assert blank["overhead"] is None


def test_alloy_only_stop_is_not_a_server_off_side():
    alloy = record_live_overhead(_live(
        off=_side("run-live-off", "off", "on", "11"),
    ))
    assert alloy["reason"] == "alloy_stop_is_not_server_off"
    assert alloy["overhead"] is None
    assert alloy["same_condition"] is False
    untouched = record_live_overhead(_live(
        off=_side("run-live-off", "off", "alloy_stopped", "11"),
    ))
    assert untouched["reason"] == "alloy_stop_is_not_server_off"
    assert untouched["overhead"] is None


def test_observation_must_actually_toggle():
    result = record_live_overhead(_live(
        on=_side("run-live-on", "off", "off", "12.5"),
    ))
    assert result["reason"] == "on_off_not_toggled"
    assert result["overhead"] is None
    assert result["measured"] is False


@pytest.mark.parametrize("patch", [
    {"condition_id": ""},
    {"condition_id": None},
    {"engine": ""},
    {"model": ""},
    {"workload_id": ""},
    {"metric": ""},
    {"concurrency": True},
    {"concurrency": 0},
    {"concurrency": "1"},
])
def test_without_one_shared_condition_there_is_no_overhead_number(patch):
    capture = _live()
    capture.update(patch)
    result = record_live_overhead(capture)
    assert result["verdict"] == "rejected"
    assert result["reason"] == "not_same_condition"
    assert result["overhead"] is None
    assert result["same_condition"] is False


def test_a_side_that_changes_the_held_condition_is_rejected():
    capture = _live()
    capture["on"] = {**capture["on"], "model": "other-model"}
    result = record_live_overhead(capture)
    assert result["reason"] == "not_same_condition"
    assert result["overhead"] is None
    assert result["same_condition"] is False


def test_a_capture_does_not_accept_the_gather_or_rewrite_history(comparison_text):
    before = comparison_text
    report = build_report(before, capture=_live())
    assert COMPARISON.read_text(encoding="utf-8") == before
    assert report["acceptance"] == "not_yet_accepted"
    assert report["outcome"] == "blocked_on_host"
    assert report["overhead"] is None
    assert report["overhead_s"] is None
    assert report["history_rewritten"] is False
    assert report["zero_overhead"] is False
    assert report["dcp_works_on_wsl"] is False
    assert report["required_host"]["executed"] is False
    assert report["live"]["verdict"] == "measured_same_condition"
    assert report["live"]["overhead"] == "1.5"
    assert report["live"]["zero_overhead"] is False
    assert report["rs9_soft_ok_redone"] is False
    assert report["live_observation_run"] is False


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_is_blocked_on_host_and_an_open_port_starts_no_contrast(comparison_text):
    down = build_report(comparison_text, base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"]["mode"] == "blocked_on_host"
    assert down["service"]["label"] == "blocked_on_host"
    assert down["service"]["reason"] == "service_down"
    assert down["service"]["soft_ok"] is True
    assert down["service"]["acceptance"] == "not_yet_accepted"
    assert down["service"]["overhead"] is None
    assert down["service"]["new_run_id"] is None
    assert down["service"]["live_observation_run"] is False
    assert down["outcome"] == "blocked_on_host"
    assert down["overhead"] is None
    assert down["required_host"]["executed"] is False

    up = build_report(comparison_text, base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["label"] == "blocked_on_host"
    assert up["service"]["reason"] == "live_contrast_not_executed"
    assert up["service"]["soft_ok"] is True
    assert up["service"]["overhead"] is None
    assert up["service"]["new_run_id"] is None
    assert up["service"]["live_observation_run"] is False
    assert up["live"] is None
    assert up["zero_overhead"] is False
    assert up["dcp_works_on_wsl"] is False


def test_rs9_soft_ok_behavior_stays_in_place():
    assert RS9_CARD == "RS-9"
    assert RS9_CLEAR == "dcp_capability_and_overhead"
    labeled = rs9_build_report()
    assert labeled["clear"] == "dcp_capability_and_overhead"
    assert labeled["dcp"]["verdict"] == "unsupported_on_wsl"
    assert labeled["overhead"]["status"] == "not_yet_accepted"
    assert labeled["overhead"]["overhead_s"] is None
    assert labeled["zero_overhead"] is False
    assert labeled["clear_does_not_mean"] == "must get DCP working on WSL"
    assert RS9_MODULE.read_text(encoding="utf-8")
    assert "import benchmarks.observation_live_overhead" not in RS9_MODULE.read_text(encoding="utf-8")


def test_missing_anchors_do_not_invent_an_overhead_or_a_dcp_pass():
    report = build_report("no observation row here")
    assert report["gap_row_present"] is False
    assert report["overhead"] is None
    assert report["outcome"] == "blocked_on_host"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["dcp_works_on_wsl"] is False
    assert report["zero_overhead"] is False
    assert report["history_rewritten"] is False


def test_cli_default_writes_blocked_on_host(tmp_path):
    output = tmp_path / "report.json"
    main(["--comparison", str(COMPARISON), "--output", str(output)])
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["clear"] == "obs_on_off_overhead"
    assert payload["soft_ok_label"] == "blocked_on_host"
    assert payload["acceptance"] == "not_yet_accepted"
    assert payload["overhead"] is None
    assert payload["zero_overhead"] is False
    assert payload["dcp_works_on_wsl"] is False
    assert payload["rs9_soft_ok_redone"] is False
    assert payload["live_observation_run"] is False


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert "obs_on_off_overhead" in document
        assert CLEAR_MEANS in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert "40991aaf20ca8155ad4ceccb17758ebc" in document
        assert OPEN_ROW in document
        assert "not_yet_accepted" in document
        assert "blocked_on_host" in document
    assert "dig HOLD" in lock
    assert "does not merge" in lock
    assert "LR-2 / W3-2" in lock
    assert "10963" in lock
    assert "11000" in lock
    assert "not RS-9 Soft-OK redo" in lock or "not a redo of RS-9 Soft-OK" in lock
    assert "## LR-2 / W3-2 — live Observation on/off overhead" in mapped
    assert "## RS-9 — Observation depth / DCP profiling / overhead contrast" in mapped
    assert "RS-9 Soft-OK stays closed and is not reopened." in mapped
    assert "## LR-1 / W3-1 — live same-request TTFT causal evidence" in mapped
    assert "unsupported on WSL" in mapped
    assert KEPT_PHRASE in mapped
    footer = (
        "Not in this file: dig, homepage, #91, RS-2, RS-4, RS-5, RS-6, RS-7, RS-8, "
        "embedding/rerank."
    )
    assert footer in mapped


def test_module_stays_outside_core():
    module = ROOT / "benchmarks/observation_live_overhead.py"
    assert "perf_benchmark" not in module.parts
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text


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
    assert counts["core"] == baseline["core"]
