"""RS-9: DCP stays unsupported on the documented WSL host; link-up is not overhead."""

from pathlib import Path

import pytest

from benchmarks.observation_dcp_overhead import (
    BASIC_FIELDS,
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    KEPT_PHRASE,
    PUBLISHED_RUN_IDS,
    SOFT_OK_WSL,
    TIP,
    build_report,
    classify_dcp,
    classify_overhead,
    counter_list,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
FINDINGS = VALIDATION / "sglang_observation_cache_findings.md"
OBSERVATION = VALIDATION / "observation.md"
LOCK = ROOT / "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md"
NARRATIVE = ROOT / "docs/research/observation-dcp-overhead-2026-10-29.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
COUNTERS = ROOT / "deploy/gpu/dcgm-counters.csv"
ROW = "两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持"
STILL_MISSING = "需要支持 profiling 的环境；监控开/关同条件性能对照尚未验收"


@pytest.fixture(scope="module")
def report():
    return build_report()


def _measured(**extra):
    record = {
        "run_id": "rs9-contrast-1",
        "overhead_measured": True,
        "same_condition": True,
        "observation_on": True,
        "observation_off": True,
        "overhead_s": "1.5",
    }
    record.update(extra)
    return record


def test_documented_wsl_dcp_is_unsupported_and_has_no_profiling_numbers(report):
    environment = report["environment"]
    assert environment["scope"] == "one_monitoring_environment"
    assert environment["fleet_claim"] is False
    assert environment["platform"] == "Windows WDDM/WSL2"
    assert environment["dcgm_exporter"] == "4.6.1-4.8.4-distroless"
    assert environment["basic_fields"] == list(BASIC_FIELDS)
    assert environment["basic_field_count"] == 3
    assert environment["basic_fields_status"] == "passed"
    assert environment["basic_fields_are_dcp"] is False
    assert environment["dcp_profiling"] == "unsupported"
    assert environment["dcp_availability"] == "unavailable"
    assert environment["dcp_supported"] is False
    assert environment["profiling_passed"] is False
    assert environment["soft_ok"] is True
    assert environment["soft_ok_label"] == SOFT_OK_WSL == "unsupported on WSL"
    assert environment["reason"] == "environment_lacks_dcp"
    assert environment["dcp_samples"] is None
    assert environment["dcp_duration_s"] is None
    host = environment["required_host"]
    assert host["role"] == "required_not_measured"
    assert host["phrase"] == "需要支持 profiling 的环境"
    assert host["kind"] == "host_where_dcgm_dcp_profiling_is_supported"
    assert host["measured"] is False
    assert host["profiling_passed"] is False
    assert host["dcp_samples"] is None
    assert host["dcp_duration_s"] is None
    assert environment["scratch_evidence"]["loaded"] is False
    assert report["dcp"]["verdict"] == "unsupported_on_wsl"
    assert report["dcp"]["soft_ok_label"] == "unsupported on WSL"
    assert report["kept_phrase"] == KEPT_PHRASE
    assert "DCP profiling 已支持" not in report["kept_phrase"]


def test_link_checks_do_not_prove_dcp_or_zero_overhead(report):
    runs = report["environment"]["runs"]
    assert [run["run_id"] for run in runs] == ["run-2809493ebe78", "run-c640b25b6c5d"]
    assert {run["run_id"] for run in runs} == set(PUBLISHED_RUN_IDS)
    assert [run["engine"] for run in runs] == ["SGLang", "vLLM"]
    for run in runs:
        assert run["role"] == "monitoring_link"
        assert run["published_link_check_phrase"] == "45 秒"
        assert run["monitor_snapshots_all_three_groups_available"] == 15
        assert run["gpu_fields"] == list(BASIC_FIELDS)
        assert run["proves_dcp"] is False
        assert run["proves_zero_overhead"] is False
        assert run["same_condition_overhead_contrast"] is False
        assert run["overhead_s"] is None
        assert run["dcp_duration_s"] is None
        assert run["dcp_samples"] is None
        assert run["profiling_passed"] is False
        assert run["clocks_strictly_synchronized"] is False
    assert runs[0]["published_limit"] == "此测试验证链路可用，未验证监控零开销"
    assert runs[1]["published_limit"] == "没有把监控通过解释成无性能开销"
    assert report["fleet_claim"] is False
    assert report["live_observation_run"] is False
    assert report["zero_overhead"] is False


def test_on_off_contrast_stays_not_yet_accepted(report):
    overhead = report["overhead"]
    assert overhead["status"] == "not_yet_accepted"
    assert overhead["same_condition"] is False
    assert overhead["measured"] is False
    assert overhead["overhead_s"] is None
    assert overhead["overhead_ratio"] is None
    assert overhead["zero_overhead"] is False
    assert overhead["zero_overhead_from_link_up"] is False
    assert overhead["link_up_proves_zero_overhead"] is False
    assert overhead["formal_matrix_observation"] == "off"
    assert overhead["diagnostic_runs_observation"] == "on"
    assert overhead["dcgm_exporter_during_formal_matrix"] == "kept_running"
    assert overhead["server_collection_toggled"] is False
    assert overhead["mix_with_cross_tool_rounds"] is False
    assert overhead["off_rule"]["already_measured"] is False
    assert "不能只停止 Alloy 抓取" in overhead["off_rule"]["rule"]
    assert report["alloy"] == {"status": "out", "reopened": False, "reason": "metric_rename_fixed_earlier"}


def test_repository_counter_list_is_basic_telemetry(report):
    counters = report["counters"]
    assert counters["basic_three_in_repository_list"] is True
    assert counters["published_pass_fields"] == list(BASIC_FIELDS)
    assert counters["published_pass_count"] == 3
    assert counters["profiling_counters_listed"] is False
    assert counters["profiling_counter_names"] == []
    assert counters["dcp_profiling"] == "unsupported"
    assert counters["profiling_passed"] is False
    assert counters["upgrades_list_to_dcp_pass"] is False
    assert not any(name.startswith("DCGM_FI_PROF_") for name in counters["names"])
    listed = counter_list("DCGM_FI_PROF_PIPE_TENSOR_ACTIVE, gauge, example\n")
    assert listed["profiling_counters_listed"] is True
    assert listed["profiling_passed"] is False
    assert listed["dcp_profiling"] == "unsupported"
    assert listed["upgrades_list_to_dcp_pass"] is False


def test_history_anchors_match_and_published_files_stay_put(report):
    before = {
        path: path.read_bytes()
        for path in (COMPARISON, RESULTS, FINDINGS, OBSERVATION, COUNTERS)
    }
    again = build_report()
    after = {path: path.read_bytes() for path in before}
    assert before == after
    assert report["history"]["sources_match_published_case"] is True
    assert report["history"]["missing_anchors"] == []
    assert report["history_rewritten"] is False
    assert again["dcp"]["verdict"] == "unsupported_on_wsl"
    comparison = COMPARISON.read_text(encoding="utf-8")
    assert ROW in comparison
    assert STILL_MISSING in comparison
    assert "DCP profiling 已支持" not in comparison
    assert "未验证监控零开销" in RESULTS.read_text(encoding="utf-8")
    assert "DCP profiling不支持，未伪造或宣称已覆盖profiling" in FINDINGS.read_text(encoding="utf-8")


def test_missing_anchor_does_not_upgrade_dcp_to_supported():
    texts = {
        name: path.read_text(encoding="utf-8")
        for name, path in {
            "comparison": COMPARISON,
            "results": RESULTS,
            "findings": FINDINGS,
            "observation": OBSERVATION,
            "sglang_matrix": VALIDATION / "sglang_seven_tool_results.md",
            "vllm_matrix": VALIDATION / "vllm_seven_tool_results.md",
            "request_analysis": ROOT / "docs/request-analysis.md",
        }.items()
    }
    texts["results"] = texts["results"].replace(
        "WSL 不支持本次 DCGM DCP profiling，基础三字段通过", ""
    )
    report = build_report(texts=texts)
    assert report["history"]["sources_match_published_case"] is False
    assert any(item.startswith("results:") for item in report["history"]["missing_anchors"])
    assert report["environment"]["dcp_profiling"] == "unsupported"
    assert report["environment"]["profiling_passed"] is False
    assert report["dcp"]["verdict"] == "unsupported_on_wsl"
    assert report["overhead"]["overhead_s"] is None
    assert report["card_failed"] is False


def test_wsl_soft_ok_points_at_an_unmeasured_required_host():
    labeled = classify_dcp({})
    assert labeled["verdict"] == "unsupported_on_wsl"
    assert labeled["reason"] == "environment_lacks_dcp"
    assert labeled["soft_ok"] is True
    assert labeled["soft_ok_label"] == "unsupported on WSL"
    assert labeled["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert labeled["dcp_samples"] is None
    assert labeled["dcp_duration_s"] is None
    assert labeled["profiling_passed"] is False
    pointed = classify_dcp({"environment": "profiling_capable_host"})
    assert pointed["verdict"] == "required_host_unmeasured"
    assert pointed["reason"] == "required_host_is_not_a_profiling_pass"
    assert pointed["named_host"] == "profiling_capable_host"
    assert pointed["soft_ok"] is True
    assert pointed["soft_ok_label"] == "unsupported on WSL"
    assert pointed["dcp_supported"] is False
    assert pointed["profiling_passed"] is False
    assert pointed["dcp_samples"] is None
    assert pointed["dcp_duration_s"] is None
    assert pointed["required_host"]["measured"] is False


def test_invented_dcp_support_samples_and_durations_are_rejected():
    assert classify_dcp({"dcp_supported": True})["reason"] == "invented_dcp"
    assert classify_dcp({"profiling_passed": True})["reason"] == "invented_dcp"
    assert classify_dcp({"dcp_profiling": "supported"})["reason"] == "invented_dcp"
    assert classify_dcp({"basic_fields_are_dcp": True})["reason"] == "invented_dcp"
    assert classify_dcp({"conclusion": "DCP profiling 已支持"})["reason"] == "invented_dcp"
    samples = classify_dcp({"dcp_samples": 3, "environment": "documented_wsl"})
    assert samples["verdict"] == "rejected"
    assert samples["reason"] == "invented_dcp"
    assert samples["dcp_samples"] is None
    assert samples["soft_ok"] is False
    duration = classify_dcp({"dcp_duration_s": "45", "environment": "profiling_capable_host"})
    assert duration["reason"] == "invented_dcp"
    assert duration["dcp_duration_s"] is None
    assert duration["profiling_passed"] is False
    honest = classify_dcp({"environment": "wsl2", "dcp_profiling": "unavailable"})
    assert honest["verdict"] == "unsupported_on_wsl"
    assert honest["soft_ok"] is True


def test_link_up_does_not_become_an_overhead_number():
    linked = classify_overhead({"link_up": True, "monitoring_available": True})
    assert linked["verdict"] == "not_yet_accepted"
    assert linked["reason"] == "link_up_is_not_overhead"
    assert linked["overhead_s"] is None
    assert linked["zero_overhead"] is False
    assert linked["soft_ok"] is True
    assert linked["card_failed"] is False
    claimed = classify_overhead({"monitoring_available": True, "zero_overhead": True})
    assert claimed["verdict"] == "rejected"
    assert claimed["reason"] == "zero_overhead_from_link_up"
    assert claimed["zero_overhead"] is False
    assert claimed["overhead_s"] is None
    words = classify_overhead({"conclusion": "overhead is zero"})
    assert words["reason"] == "zero_overhead_from_link_up"


def test_unmeasured_and_inexact_overhead_numbers_are_rejected():
    assert classify_overhead({"overhead_s": "1.5"})["reason"] == "overhead_not_measured"
    assert classify_overhead({
        "overhead_s": "1.5",
        "overhead_measured": True,
        "same_condition": False,
    })["reason"] == "overhead_not_measured"
    assert classify_overhead(_measured(overhead_s=1.5))["reason"] == "overhead_not_exact"
    assert classify_overhead(_measured(overhead_s="1.5", overhead_ratio="0.1"))["reason"] == (
        "overhead_not_exact"
    )
    assert classify_overhead(_measured(run_id="run-2809493ebe78"))["reason"] == "new_run_id_required"
    assert classify_overhead(_measured(run_id="run-c640b25b6c5d"))["reason"] == "new_run_id_required"
    assert classify_overhead(_measured(observation_off=False))["reason"] == "on_off_sides_unspecified"


def test_measured_delta_does_not_rewrite_the_published_row_or_claim_zero():
    measured = classify_overhead(_measured())
    assert measured["verdict"] == "measured_same_condition"
    assert measured["overhead_s"] == "1.5"
    assert measured["zero_overhead"] is False
    assert measured["published_row_rewritten"] is False
    assert measured["soft_ok"] is True
    zero = classify_overhead(_measured(overhead_s=0))
    assert zero["verdict"] == "measured_same_condition"
    assert zero["overhead_s"] == "0"
    assert zero["zero_overhead"] is False
    assert zero["zero_overhead_from_link_up"] is False
    report = build_report(reverify=_measured())
    assert report["overhead"]["status"] == "not_yet_accepted"
    assert report["overhead"]["overhead_s"] is None
    assert report["overhead"]["zero_overhead"] is False
    assert report["reverify"]["overhead"]["overhead_s"] == "1.5"
    assert report["reverify_accepted"] is True
    assert report["environment"]["dcp_profiling"] == "unsupported"
    assert report["history_rewritten"] is False


def test_not_reproduced_contrast_adds_no_duration():
    result = classify_overhead({"run_id": "rs9-contrast-2", "contrast_reproduced": False})
    assert result["verdict"] == "not_reproduced"
    assert result["reason"] == "same_condition_contrast_not_reproduced"
    assert result["overhead_s"] is None
    assert result["dcp_duration_s"] is None
    assert result["soft_ok"] is True
    assert result["card_failed"] is False
    flagged = classify_overhead({"contrast_reproduced": True})
    assert flagged["verdict"] == "not_yet_accepted"
    assert flagged["reason"] == "reproduced_flag_without_measurement"
    assert flagged["overhead_s"] is None
    idle = classify_overhead({})
    assert idle["reason"] == "same_condition_contrast_not_in_gather"
    assert idle["overhead_s"] is None


def test_closed_cards_fleet_and_alloy_do_not_close_or_reopen():
    ignored = classify_dcp({"closed_cards": ["RS-1", "RS-3"]})
    assert ignored["verdict"] == "unsupported_on_wsl"
    assert ignored["closed_cards_ignored"] == ["RS-1", "RS-3"]
    assert ignored["not_closed_by"] == ["RS-1", "RS-3"]
    fleet = classify_dcp({"fleet_claim": True, "dcp_supported": True})
    assert fleet["reason"] == "fleet_claim_refused"
    assert fleet["fleet_claim"] is False
    assert fleet["dcp_supported"] is False
    alloy = classify_overhead({"reopen_alloy": True, "overhead_s": "1"})
    assert alloy["reason"] == "alloy_out"
    assert alloy["alloy_reopened"] is False
    assert alloy["overhead_s"] is None


def test_a_rejected_reverify_does_not_replace_the_published_labels():
    report = build_report(reverify={"dcp_supported": True, "zero_overhead": True})
    assert report["reverify"]["dcp"]["reason"] == "invented_dcp"
    assert report["reverify"]["overhead"]["reason"] == "zero_overhead_from_link_up"
    assert report["reverify_accepted"] is False
    assert report["dcp"]["verdict"] == "unsupported_on_wsl"
    assert report["environment"]["profiling_passed"] is False
    assert report["overhead"]["status"] == "not_yet_accepted"
    assert report["overhead"]["zero_overhead"] is False
    assert report["card_failed"] is False
    assert report["alloy"]["reopened"] is False


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_is_offline_and_service_up_starts_no_observation_run():
    down = build_report(base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"]["mode"] == "offline"
    assert down["service"]["reason"] == "service_down"
    assert down["service"]["live_observation_run"] is False
    assert down["service"]["overhead_s"] is None
    assert down["service"]["dcp_duration_s"] is None
    assert down["service"]["dcp_samples"] is None
    assert down["service"]["profiling_passed"] is False
    assert down["service"]["zero_overhead"] is False
    assert down["service"]["soft_ok"] is True
    assert down["service"]["clear_does_not_mean"] == "must get DCP working on WSL"
    assert down["card_failed"] is False
    up = build_report(base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["reason"] == "live_contrast_not_executed"
    assert up["service"]["live_observation_run"] is False
    assert up["service"]["new_run_id"] is None
    assert up["service"]["overhead_s"] is None
    assert up["service"]["profiling_passed"] is False
    assert up["environment"]["dcp_profiling"] == "unsupported"
    idle = build_report()
    assert idle["service"]["mode"] == "offline"
    assert idle["service"]["reason"] == "no_service_requested"


def test_report_cites_the_locked_sources_and_stays_outside_core(report):
    citations = report["citations"]
    assert citations["tip"] == TIP == "df982c9e1b1400d7c39b7e5b19f18f6a0a635c74"
    assert citations["wave"] == "Wave-2 Eng order 3rd"
    assert citations["notion"].endswith("40891aaf20ca81209a0ac75fed8d4550")
    assert citations["epic"].endswith("40891aaf20ca819a9cbff4c1afdb0550")
    assert citations["lock"].endswith("ac-lock-2026-10-29-rs9-observation-dcp-overhead.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["results"].endswith("RESULTS.md")
    assert len(citations["gather"]) == 5
    assert report["card"] == CARD
    assert report["clear"] == CLEAR
    assert report["clear_means"] == CLEAR_MEANS
    assert report["clear_does_not_mean"] == "must get DCP working on WSL"
    assert report["not_closed_by"] == ["RS-1", "RS-3"]
    assert report["formula_changed"] is False
    assert report["out_of_scope"][:6] == [
        "homepage", "dig", "#91", "RS-6", "RS-2", "embedding/rerank",
    ]
    assert "Alloy redo" in report["out_of_scope"]
    assert "43/43" in report["out_of_scope"]
    module = ROOT / "benchmarks/observation_dcp_overhead.py"
    assert "perf_benchmark" not in module.parts
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "observation.py" not in text


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert "unsupported on WSL" in document
        assert KEPT_PHRASE in document
        assert "40891aaf20ca81209a0ac75fed8d4550" in document
    assert "must get DCP working on WSL" in lock
    assert "must get DCP working on WSL" in narrative
    assert "Eng order 3rd" in lock
    assert "40891aaf20ca819a9cbff4c1afdb0550" in lock
    assert "## RS-1 — cross-tool TTFT" in mapped
    assert "## RS-3 — one AISBench wait" in mapped
    assert "## RS-9 — Observation depth / DCP profiling / overhead contrast" in mapped
    assert "RS-1 being done does not close RS-3" in mapped
    assert ROW in COMPARISON.read_text(encoding="utf-8")


def test_codex116_residual_splits_unconfigured_from_probed_blocked():
    """The mandated DCP file also checks the #116 honesty split."""
    from benchmarks.observation_host_evidence import (
        CLEAR as HONEST_CLEAR,
        build_report as honest_report,
    )

    idle = honest_report("row")
    assert idle["clear"] == HONEST_CLEAR == "obs_host_evidence_honest"
    assert idle["reason"] == "no_host_requested"
    assert idle["host_unavailable"] is None
    assert idle["no_host_requested_is_host_unavailable"] is False
    assert idle["overhead"] is None
    assert idle["overhead_null_is_zero"] is False
    assert idle["overhead_null_is_pass"] is False
    assert idle["overhead_null_is_monitoring_pass"] is False
    assert idle["formal_done"] is False
    assert idle["formal_soft_ok"] is False
    assert idle["monitoring_overhead_pass"] is False

    class _Down:
        def open(self, _url):
            raise TimeoutError("timed out")

    probed = honest_report(
        "row",
        base_url="http://100.113.93.11:30000",
        transport=_Down(),
        clock=lambda: "2026-11-04T03:00:00+00:00",
    )
    assert probed["reason"] == "host_unavailable"
    assert probed["host_unavailable"] == {
        "probed_at": "2026-11-04T03:00:00+00:00",
        "target": "http://100.113.93.11:30000/v1/models",
        "probe_result": "TimeoutError: timed out",
    }
    assert probed["overhead"] is None
    assert probed["formal_done"] is False
    assert probed["reason"] != "no_host_requested"
