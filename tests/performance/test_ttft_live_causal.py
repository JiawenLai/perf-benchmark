"""LR-1: a live same-request clock and send→first-output segment, not RS-1 labels."""

from pathlib import Path

import pytest

from benchmarks.ttft_cross_tool_provenance import (
    CARD as RS1_CARD,
    DEFINITIONS,
    classify_same_request as rs1_classify,
)
from benchmarks.ttft_live_causal import (
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    NATIVE_DEFINITIONS,
    TIP,
    WAVE,
    build_report,
    record_live_causal,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
SGLANG = VALIDATION / "sglang_seven_tool_results.md"
VLLM = VALIDATION / "vllm_seven_tool_results.md"
LOCK = ROOT / "researchy/ac-lock-2026-10-30-lr1-ttft-causal.md"
NARRATIVE = ROOT / "docs/research/ttft-live-causal-2026-10-30.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
OPEN_ROW = "工具间 TTFT 差异"
OPEN_EVIDENCE = "vLLM bench 在部分 C4 组明显较低，TPOT 接近"
OPEN_MISSING = "同一请求时钟及发送/首输出语义的逐段对照，才能定位原因"


def _live(**overrides):
    capture = {
        "source": "live",
        "request_id": "req-1",
        "clock": "shared_monotonic",
        "clock_id": "client-monotonic",
        "tool": "perf-benchmark",
        "predicate_id": "component_mask_nonzero",
        "stamps": {"send": 0, "first_output": 2_000_000},
    }
    capture.update(overrides)
    return capture


@pytest.fixture(scope="module")
def comparison_text():
    return COMPARISON.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def report(comparison_text):
    return build_report(comparison_text)


def test_default_report_is_the_live_contract_and_measures_nothing(report):
    assert report["card"] == CARD == "LR-1"
    assert report["wave"] == WAVE == "W3-1"
    assert report["tip"] == TIP == "04b636e9ca760876d954e43559edc5a907bc995e"
    assert report["clear"] == CLEAR == "ttft_live_causal"
    assert report["clear_means"] == CLEAR_MEANS
    assert CLEAR_MEANS == "live same-request clock + send→first-output causal evidence"
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert CLEAR_DOES_NOT_MEAN == (
        "all cross-tool TTFT gaps gone; engine ranking; redo of RS-1 Soft-OK"
    )
    assert report["engine_ranking"] is False
    assert report["formula_changed"] is False
    assert report["gaps_closed"] is False
    assert report["history_rewritten"] is False
    assert report["rs1_soft_ok_redone"] is False
    assert report["rs1_clear"] == "provenance"
    assert report["not_closed_by"] == ["RS-1"]
    assert report["acceptance"] == "not_yet_accepted"
    assert report["soft_ok"] is True
    assert report["measured_ttft_ms"] is None
    assert report["published_means_are_live_causal"] is False
    assert report["live"] is None
    assert report["dig_hold"] is True
    assert report["wave2_reopened"] is False
    assert report["scope"] == "LR-1/W3-1"
    assert report["gap_row_present"] is True
    assert report["definitions_distinct"] is True
    check = report["required_live_check"]
    assert check["role"] == "required_not_measured"
    assert check["executed"] is False
    assert check["measured"] is False
    assert check["appointment_recorded"] is False
    assert OPEN_MISSING in check["phrase"]
    assert report["service"]["mode"] == "offline"
    assert report["service"]["label"] == "offline"
    assert report["service"]["reason"] == "no_service_requested"
    assert report["service"]["soft_ok"] is True
    assert report["service"]["acceptance"] == "not_yet_accepted"
    assert report["service"]["measured_ttft_ms"] is None
    assert report["service"]["new_run_id"] is None


def test_citations_name_the_open_ttft_row_and_the_gather(report):
    citations = report["citations"]
    assert citations["notion"].endswith("40991aaf20ca81019f75d4ed5a3d1632")
    assert citations["lock"].endswith("ac-lock-2026-10-30-lr1-ttft-causal.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["open_ttft_row"] == OPEN_ROW
    assert citations["results"].endswith("RESULTS.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["gather"] == (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
    )
    assert citations["rs1_lock"].endswith("ac-lock-2026-10-29-rs1-ttft-cross-tool.md")
    for path in (RESULTS, COMPARISON, VLLM, SGLANG, MAP):
        assert path.is_file()


def test_published_history_stays_and_is_not_a_measured_ttft(report, comparison_text):
    for literal in (OPEN_ROW, OPEN_EVIDENCE, OPEN_MISSING, "TTFT 的差异比解码阶段明显",
                    "尚未完成跨客户端相同请求时钟、首输出定义及实际发出节奏的逐段因果对照",
                    "72.765", "156.392"):
        assert literal in comparison_text
    assert report["measured_ttft_ms"] is None
    assert report["published_means_are_live_causal"] is False
    assert "72.765" not in str(report["measured_ttft_ms"])


def test_tool_native_definitions_stay_the_rs1_objects():
    assert NATIVE_DEFINITIONS is DEFINITIONS
    assert DEFINITIONS["perf-benchmark"]["counts_role_only"] is False
    assert DEFINITIONS["vllm"]["published_matrix_variant"] == "unmapped"
    assert DEFINITIONS["vllm"]["counts_role_only"] == "depends_on_unmapped_variant"
    assert DEFINITIONS["aisbench"]["counts_usage_only"] is True
    assert DEFINITIONS["sglang"]["counts_role_only"] is False
    assert (
        DEFINITIONS["perf-benchmark"]["first_output"]
        != DEFINITIONS["vllm"]["first_output_variants"]["pre_62341_and_vllm_0_32_0"]
    )


def test_live_stamps_record_the_send_to_first_output_segment():
    result = record_live_causal(_live(
        order=("send", "role_frame", "first_output"),
        stamps={"send": 1_000, "role_frame": 1_400, "first_output": 1_900},
        formula_changed=True,
        engine_ranking=True,
        gaps_closed=True,
        closed_cards=["RS-1"],
    ))
    assert result["verdict"] == "live_causal"
    assert result["clear"] == "ttft_live_causal"
    assert result["capture_recorded"] is True
    assert result["measured_segment"] is True
    assert result["measurement_source"] == "live_stamps"
    assert result["send_to_first_output_ns"] == 900
    assert sum(part["ns"] for part in result["segment"]["parts"]) == 900
    assert result["segment"]["decomposition"] == "observed"
    assert result["measured_ttft_ms"] == "0.0009"
    assert result["engine_ranking"] is False
    assert result["formula_changed"] is False
    assert result["gaps_closed"] is False
    assert result["rs1_soft_ok_redone"] is False
    assert result["not_closed_by"] == ["RS-1"]
    assert result["acceptance"] == "not_yet_accepted"
    assert result["native_definition"] is DEFINITIONS["perf-benchmark"]


def test_missing_middle_stays_unobserved_and_is_not_zero_filled():
    result = record_live_causal(_live(
        order=("send", "role_frame", "first_output"),
        stamps={"send": 10, "role_frame": None, "first_output": 40},
    ))
    assert result["verdict"] == "live_causal"
    assert result["send_to_first_output_ns"] == 30
    assert result["segment"]["decomposition"] == "unobserved"
    assert result["segment"]["parts"] is None
    assert 0 not in result["segment"]["missing"]


def test_estimate_published_mean_and_provenance_are_not_measured():
    estimate = record_live_causal(_live(source="estimate", declared_ttft_ms="156.392"))
    assert estimate["verdict"] == "rejected"
    assert estimate["reason"] == "estimate_is_not_measured"
    assert estimate["measured_ttft_ms"] is None
    assert estimate["measured_segment"] is False
    assert estimate["capture_recorded"] is False
    assert "send_to_first_output_ns" not in estimate

    flagged = record_live_causal(_live(estimated=True, declared_ttft_ms="156.392"))
    assert flagged["reason"] == "estimate_is_not_measured"
    assert flagged["measured_ttft_ms"] is None

    published = record_live_causal(_live(source="published_mean", declared_ttft_ms="72.765"))
    assert published["reason"] == "published_mean_is_not_live_causal"
    assert published["measured_ttft_ms"] is None
    assert "send_to_first_output_ns" not in published

    provenance = record_live_causal(_live(source="provenance", clear="provenance"))
    assert provenance["reason"] == "rs1_provenance_is_not_live_causal"
    assert provenance["clear"] == "ttft_live_causal"
    assert provenance["rs1_soft_ok_redone"] is False
    assert provenance["measured_ttft_ms"] is None
    assert "peer" not in provenance


def test_declared_milliseconds_cannot_override_live_stamps():
    rejected = record_live_causal(_live(declared_ttft_ms="72.765"))
    assert rejected["verdict"] == "rejected"
    assert rejected["reason"] == "declared_ttft_disagrees_with_stamps"
    assert rejected["measured_ttft_ms"] is None
    assert rejected["measured_segment"] is False
    assert rejected["segment"]["send_to_first_output_ns"] == 2_000_000

    kept = record_live_causal(_live(declared_ttft_ms="2.0"))
    assert kept["verdict"] == "live_causal"
    assert kept["measured_ttft_ms"] == "2"
    assert kept["measurement_source"] == "live_stamps"


@pytest.mark.parametrize("patch", [
    {"request_id": ""},
    {"request_id": None},
    {"clock": "separate_process"},
    {"clock_id": ""},
    {"clock_id": None},
    {"clock_id": 7},
])
def test_without_one_shared_request_clock_there_is_no_measured_span(patch):
    capture = _live()
    capture.update(patch)
    result = record_live_causal(capture)
    assert result["verdict"] == "non_comparable"
    assert result["reason"] == "no_shared_request_clock"
    assert result["measured_ttft_ms"] is None
    assert result["measured_segment"] is False
    assert "send_to_first_output_ns" not in result


def test_unknown_tool_is_rejected_instead_of_merged():
    result = record_live_causal(_live(tool="merged-clock"))
    assert result["verdict"] == "rejected"
    assert result["reason"] == "unknown_tool"
    assert result["measured_ttft_ms"] is None
    assert "native_definition" not in result


@pytest.mark.parametrize("bad,reason", [
    ({"send": 20, "first_output": 10}, "reversed_timing"),
    ({"send": 1.5, "first_output": 2}, "clock_not_integer_ns"),
    ({"send": True, "first_output": 2}, "clock_not_integer_ns"),
])
def test_reversed_or_non_integer_clocks_are_rejected(bad, reason):
    result = record_live_causal(_live(stamps=bad))
    assert result["verdict"] == "rejected"
    assert result["reason"] == reason
    assert result["measured_ttft_ms"] is None
    assert result["measured_segment"] is False


def test_distinct_predicates_do_not_subtract():
    result = record_live_causal(_live(
        stamps={"send": 1_000, "first_output": 1_900},
        peer=_live(
            tool="vllm",
            predicate_id="nonempty_choices",
            stamps={"send": 1_000, "first_output": 1_500},
        ),
    ))
    assert result["verdict"] == "live_causal"
    assert result["peer"]["own_segment"] == "live_causal"
    assert result["peer"]["verdict"] == "semantics_unmapped"
    assert result["peer"]["measured_segment"] is True
    assert "residual_ns" not in result["peer"]
    assert result["peer"]["engine_ranking"] is False
    assert result["peer"]["gaps_closed"] is False
    assert result["native_definition"]["counts_role_only"] is False
    assert result["peer"]["native_definition"]["published_matrix_variant"] == "unmapped"
    assert result["gaps_closed"] is False


def test_same_request_clock_and_predicate_record_a_residual_without_a_ranking():
    result = record_live_causal(_live(
        stamps={"send": 1_000, "first_output": 1_900},
        peer=_live(
            tool="vllm",
            predicate_id="component_mask_nonzero",
            stamps={"send": 1_000, "first_output": 1_500},
        ),
    ))
    assert result["verdict"] == "live_causal"
    assert result["peer"]["verdict"] == "mapped_residual"
    assert result["peer"]["status"] == "warn"
    assert result["peer"]["residual_ns"] == 400
    assert result["peer"]["own_segment"] == "live_causal"
    assert result["peer"]["engine_ranking"] is False
    assert result["peer"]["gaps_closed"] is False
    assert result["engine_ranking"] is False
    assert result["gaps_closed"] is False
    assert result["formula_changed"] is False


@pytest.mark.parametrize("patch", [
    {"clock_id": "other-process"},
    {"request_id": "req-2"},
])
def test_a_different_request_or_clock_is_not_comparable(patch):
    peer = _live(stamps={"send": 1_000, "first_output": 1_500})
    peer.update(patch)
    result = record_live_causal(_live(stamps={"send": 1_000, "first_output": 1_900}, peer=peer))
    assert result["verdict"] == "live_causal"
    assert result["peer"]["own_segment"] == "live_causal"
    assert result["peer"]["verdict"] == "non_comparable"
    assert result["peer"]["reason"] == "no_shared_request_clock"
    assert "residual_ns" not in result["peer"]


def test_an_estimate_peer_is_not_subtracted_from_a_live_segment():
    result = record_live_causal(_live(peer=_live(source="estimate", declared_ttft_ms="72.765")))
    assert result["verdict"] == "live_causal"
    assert result["peer"]["verdict"] == "rejected"
    assert result["peer"]["reason"] == "estimate_is_not_measured"
    assert "residual_ns" not in result["peer"]
    assert result["measured_ttft_ms"] == "2"


def test_a_capture_does_not_accept_the_gather_or_rewrite_history(comparison_text):
    before = comparison_text
    report = build_report(before, capture=_live())
    assert COMPARISON.read_text(encoding="utf-8") == before
    assert report["acceptance"] == "not_yet_accepted"
    assert report["measured_ttft_ms"] is None
    assert report["history_rewritten"] is False
    assert report["gaps_closed"] is False
    assert report["required_live_check"]["executed"] is False
    assert report["live"]["verdict"] == "live_causal"
    assert report["live"]["measured_ttft_ms"] == "2"
    assert report["rs1_soft_ok_redone"] is False


def _refuse(_url):
    raise ConnectionError("down")


def test_service_down_is_offline_soft_ok_and_an_open_port_starts_no_check(comparison_text):
    down = build_report(comparison_text, base_url="http://127.0.0.1:30000", opener=_refuse)
    assert down["service"]["mode"] == "offline"
    assert down["service"]["label"] == "offline"
    assert down["service"]["reason"] == "service_down"
    assert down["service"]["soft_ok"] is True
    assert down["service"]["acceptance"] == "not_yet_accepted"
    assert down["service"]["measured_ttft_ms"] is None
    assert down["service"]["new_run_id"] is None
    assert down["acceptance"] == "not_yet_accepted"
    assert down["measured_ttft_ms"] is None
    assert down["required_live_check"]["executed"] is False

    up = build_report(comparison_text, base_url="http://127.0.0.1:30000", opener=lambda url: None)
    assert up["service"]["mode"] == "service_up"
    assert up["service"]["label"] == "live_check_not_executed"
    assert up["service"]["reason"] == "live_check_not_executed"
    assert up["service"]["soft_ok"] is True
    assert up["service"]["measured_ttft_ms"] is None
    assert up["service"]["new_run_id"] is None
    assert up["live"] is None
    assert up["gaps_closed"] is False


def test_rs1_provenance_behavior_stays_in_place():
    assert RS1_CARD == "RS-1"
    labeled = rs1_classify({
        "clock": "separate_process",
        "first_output": "same_predicate",
        "peer_ttft_ms": "72.765",
        "closed_cards": ["RS-5", "RS-8"],
    })
    assert labeled["clear"] == "provenance"
    assert labeled["verdict"] == "non_comparable"
    assert labeled["our_trial_ttft_ms"] is None
    assert labeled["engine_ranking"] is False


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert "ttft_live_causal" in document
        assert CLEAR_MEANS in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert "40991aaf20ca81019f75d4ed5a3d1632" in document
        assert OPEN_ROW in document
        assert "not_yet_accepted" in document
        assert "offline" in document
    assert "dig HOLD" in lock
    assert "does not merge" in lock
    assert "LR-1 / W3-1" in lock
    assert "10963" in lock
    assert "11000" in lock
    assert "## LR-1 / W3-1 — live same-request TTFT causal evidence" in mapped
    assert "## RS-1 — cross-tool TTFT" in mapped
    assert "This row stays RS-1 Soft-OK provenance and is not reopened." in mapped
    assert "Wave-2 rows above stay recorded and are not reopened as undone." in mapped
    footer = (
        "Not in this file: dig, homepage, #91, RS-2, RS-4, RS-5, RS-6, RS-7, RS-8, "
        "embedding/rerank."
    )
    assert footer in mapped
    assert "RS-11, RS-12" not in mapped


def test_module_stays_outside_core():
    module = ROOT / "benchmarks/ttft_live_causal.py"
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
