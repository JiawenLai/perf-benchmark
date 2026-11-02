"""W4-1: competitor compare on random + shared datasets. Soft-OK is not Formal."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from benchmarks.competitor_random_shared import (
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    COMPETITOR_CATALOG,
    FORMAL_STAMP_TIP,
    IMAGE_PREFIX,
    LIVE_BASE_URL,
    PARENT_TIP,
    PRIOR_IMAGE_PREFIX,
    RUN_ID_RE,
    TIP,
    TIP_MOVE,
    VLLM_IMAGE_PREFIX,
    VLLM_IMAGE_REPO,
    WAVE,
    build_report,
    main,
    mint_run_id,
    record_compare,
)


ROOT = Path(__file__).resolve().parents[2]
COMPARISON = (
    ROOT / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
RESULTS = ROOT / "benchmarks/real_serving_validation_2026_10_28/RESULTS.md"
LOCK = ROOT / "researchy/ac-lock-2026-11-01-w4-1-competitor-random-shared.md"
NARRATIVE = ROOT / "docs/research/competitor-random-shared-2026-11-01.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
EVIDENCE = ROOT / "qa/w4-1-competitor-random-shared"
W4_3_LOCK = ROOT / "researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md"
W4_4_LOCK = ROOT / "researchy/ac-lock-2026-11-01-w4-4-cache-salt-prefix.md"
W4_4_MODULE = ROOT / "benchmarks/cache_salt_prefix_dual_run.py"


def _require_local_evidence(*names: str) -> None:
    missing = [name for name in names if not (EVIDENCE / name).is_file()]
    if not missing:
        return
    rel = EVIDENCE.relative_to(ROOT).as_posix()
    listed = ", ".join(f"{rel}/{name}" for name in missing)
    pytest.skip(f"local QA evidence is not in this checkout: {listed}")


def _rid(number):
    return f"run-w4-{number:012x}"


def _cell(tool, run_id, integrity="passed", **extra):
    row = {"tool": tool, "integrity": integrity}
    if run_id is not None:
        row["run_id"] = run_id
    if integrity == "passed":
        row.setdefault("succeeded", 16)
        row.setdefault("failed", 0)
    row.update(extra)
    return row


def _dataset(name, cells, **extra):
    row = {"dataset": name, "cells": cells}
    row.update(extra)
    return row


def _pair(start):
    return [
        _dataset(
            "random",
            [
                _cell("perf-benchmark", _rid(start)),
                _cell("GuideLLM", _rid(start + 1), integrity="tool_limit", missing=["output_policy"]),
            ],
        ),
        _dataset(
            "gsm8k",
            [
                _cell("perf-benchmark", _rid(start + 2)),
                _cell("guidellm", _rid(start + 3), integrity="tool_limit", missing=["output_policy"]),
            ],
        ),
    ]


def _engine(engine, image_id, datasets, **extra):
    repo = (
        "docker.xuanyuan.run/lmsysorg/sglang:latest"
        if engine == "sglang"
        else VLLM_IMAGE_REPO
    )
    row = {
        "engine": engine,
        "image_repo": repo,
        "image_id": image_id,
        "owned_by": engine,
        "metrics": "on",
        "datasets": datasets,
    }
    if engine == "sglang":
        row["container"] = "perf-validation-sglang"
    row.update(extra)
    return row


def _live(**overrides):
    capture = {
        "source": "live",
        "model": "Qwen3.5-4B",
        "base_url": LIVE_BASE_URL,
        "engines": [
            _engine("sglang", "sha256:f832b5c39559abcdef", _pair(1)),
            _engine("vllm", "sha256:wave4vllmdeadbeef", _pair(5)),
        ],
    }
    capture.update(overrides)
    return capture


def _texts():
    return COMPARISON.read_text(encoding="utf-8"), RESULTS.read_text(encoding="utf-8")


class _Down:
    def models(self, _base_url):
        raise TimeoutError("down")

    def metrics(self, _base_url):
        raise AssertionError("metrics must not be called after models fails")


class _MetricsOn:
    def __init__(self, *, metrics_status=200, nbytes=32, owned_by="sglang", model_status=200):
        self.calls = []
        self.metrics_status = metrics_status
        self.nbytes = nbytes
        self.owned_by = owned_by
        self.model_status = model_status

    def models(self, _base_url):
        self.calls.append("models")
        return {
            "status": self.model_status,
            "model_ids": ["Qwen3.5-4B"] if self.model_status == 200 else [],
            "owned_by": {"Qwen3.5-4B": self.owned_by} if self.model_status == 200 else {},
            "nbytes": 40,
        }

    def metrics(self, _base_url):
        self.calls.append("metrics")
        return {"status": self.metrics_status, "nbytes": self.nbytes}


def test_default_report_is_no_host_requested_and_does_not_close_formal():
    comparison, results = _texts()
    report = build_report(comparison, results)
    assert report["card"] == CARD == "W4-1"
    assert report["wave"] == WAVE == "W4-1"
    assert report["tip"] == TIP == "cf546068dbeaa6587674fd0472e17a6f8b5c81d2"
    assert report["parent_tip"] == PARENT_TIP == "3912814131a924c42dda7c6b31564db170ee9b02"
    assert report["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert FORMAL_STAMP_TIP == "0f3df1030814ebb73d1fb91023fa666712b03531"
    assert report["tip_move"] == TIP_MOVE == "after #119"
    assert report["formal_stamp"] == "Wave-4 OPEN"
    assert report["clear"] == CLEAR == "competitor_random_shared"
    assert report["clear_means"] == CLEAR_MEANS
    assert "formal_done" not in CLEAR_MEANS or "Formal Soft-OK" in CLEAR_MEANS
    assert "random + shared datasets" in CLEAR_MEANS
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert "Soft-OK MATRIX alone" in CLEAR_DOES_NOT_MEAN
    assert "no_host_requested alone" in CLEAR_DOES_NOT_MEAN
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "no_host_requested"
    assert report["reason"] != "host_unavailable"
    assert report["soft_ok_label"] == "no_host_requested"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["formal_soft_ok"] is False
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["no_host_requested_closes_formal"] is False
    assert report["no_host_requested_is_host_unavailable"] is False
    assert report["no_host_requested_is_formal_soft_ok"] is False
    assert report["eng_allows_blocked_on_host_as_done"] is False
    assert report["eng_prefers_live"] is True
    assert report["pass_rate"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["matrix_reused_as_formal"] is False
    assert report["matrix_numbers_invented"] is False
    assert report["metrics_on"] is False
    assert report["comparison_executed"] is False
    assert report["competitors_started"] is False
    assert report["observation_started"] is False
    assert report["image_verified"] is False
    assert report["w4_2_redone"] is False
    assert report["w4_3_redone"] is False
    assert report["w4_4_redone"] is False
    assert report["dig_hold"] is True
    assert report["scope"] == "W4-1"
    assert report["history_present"] is True
    assert report["history_rewritten"] is False
    assert report["live"] is None
    assert report["run_ids"] is None
    assert report["datasets"] == ["random", "gsm8k"]
    assert report["shared_dataset"] == "gsm8k"
    assert report["competitor_catalog"] == list(COMPETITOR_CATALOG)
    assert report["configured_sglang_image_prefix"] == IMAGE_PREFIX == "f832b5c39559"
    assert report["configured_vllm_image_prefix"] is VLLM_IMAGE_PREFIX is None
    assert report["configured_vllm_image_repo"] == VLLM_IMAGE_REPO
    assert report["prior_image_prefix"] == PRIOR_IMAGE_PREFIX == "06e4f2ed21af"
    assert report["engine_order"] == ["sglang", "vllm"]
    assert report["live_base_url"] == LIVE_BASE_URL
    assert report["run_id_pattern"] == "run-w4-<12 lowercase hex>"
    assert report["evidence_dir"] == "qa/w4-1-competitor-random-shared"
    check = report["required_host"]
    assert check["role"] == "required_not_measured"
    assert check["executed"] is False
    assert check["measured"] is False
    assert check["formal_done"] is False
    assert check["pass_rate"] is None
    assert check["order"] == ["sglang", "vllm"]
    assert check["datasets"] == ["random", "gsm8k"]
    assert check["vllm"]["image_prefix"] is None
    assert report["service"]["reason"] == "no_host_requested"
    assert report["service"]["formal_done"] is False
    assert report["service"]["pass_rate"] is None
    assert report["service"]["run_ids"] is None
    assert report["service"]["comparison_executed"] is False
    assert report["service"]["competitors_started"] is False
    assert report["service"]["vllm_phase"] == "not_executed"
    assert "probed_at" not in report["service"]
    for item in ("W4-2", "W4-3 redo", "W4-4 redo", "dig", "homepage", "alloy", "codex residual"):
        assert item in report["excluded"]


def test_citations_name_w4_1_and_leave_history_in_place():
    report = build_report("no matrix", "no matrix")
    citations = report["citations"]
    assert citations["tip"] == TIP
    assert citations["parent_tip"] == PARENT_TIP
    assert citations["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert citations["notion"].endswith("40a91aaf20ca81aebeb0de5f06d46a59")
    assert citations["epic"].endswith("40a91aaf20ca817ba41ce41ba6e5d6db")
    assert citations["lock"].endswith("ac-lock-2026-11-01-w4-1-competitor-random-shared.md")
    assert citations["w4_3_lock"].endswith("ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md")
    assert citations["w4_4_lock"].endswith("ac-lock-2026-11-01-w4-4-cache-salt-prefix.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["results"].endswith("RESULTS.md")
    assert citations["evidence"] == "qa/w4-1-competitor-random-shared"
    assert citations["run_id_minting"].endswith("run-id-minting.md")
    assert citations["vllm_image_prefix"] is None
    assert citations["sglang_image_prefix"] == "f832b5c39559"
    assert citations["shared_dataset"] == "gsm8k"
    assert "perf-benchmark" in citations["competitor_catalog"]
    assert "aiperf" in citations["competitor_catalog"]
    for path in (
        LOCK,
        NARRATIVE,
        MAP,
        W4_3_LOCK,
        W4_4_LOCK,
        W4_4_MODULE,
        COMPARISON,
        RESULTS,
    ):
        assert path.is_file()
    assert report["history_present"] is False
    assert report["pass_rate"] is None
    module = ROOT / "benchmarks/competitor_random_shared.py"
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "perf_benchmark" not in module.parts


def test_unreachable_host_is_distinct_from_no_host_requested():
    comparison, results = _texts()
    report = build_report(comparison, results, base_url=LIVE_BASE_URL, transport=_Down())
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "host_unavailable"
    assert report["reason"] != "no_host_requested"
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["formal_done"] is False
    assert report["formal_soft_ok"] is False
    assert report["pass_rate"] is None
    assert report["null_metrics_as_zero"] is False
    assert report["zero_claim"] is False
    assert report["run_ids"] is None
    assert report["metrics_on"] is False
    assert report["comparison_executed"] is False
    assert report["competitors_started"] is False
    assert report["required_host"]["executed"] is False
    assert report["service"]["vllm_phase"] == "not_executed"
    assert report["service"]["target"] == LIVE_BASE_URL
    assert report["service"]["probe_result"]["models"] == "TimeoutError"
    assert report["service"]["probed_at"].endswith("+00:00")
    assert report["no_host_requested_is_host_unavailable"] is False


def test_metrics_on_does_not_launch_a_compare_or_invent_a_pass_rate():
    transport = _MetricsOn()
    comparison, results = _texts()
    report = build_report(comparison, results, base_url=LIVE_BASE_URL, transport=transport)
    assert transport.calls == ["models", "metrics"]
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["reason"] == "live_contrast_not_executed"
    assert report["outcome"] != "blocked_on_host"
    assert report["service"]["metrics_http_status"] == 200
    assert report["service"]["probed_engine"] == "sglang"
    assert report["service"]["vllm_phase"] == "not_executed"
    assert report["metrics_on"] is True
    assert report["formal_done"] is False
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["pass_rate"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["matrix_reused_as_formal"] is False
    assert report["run_ids"] is None
    assert report["comparison_executed"] is False
    assert report["competitors_started"] is False
    assert report["observation_started"] is False
    assert report["required_host"]["executed"] is False


def test_metrics_off_and_model_mismatches_stay_unmeasured():
    comparison, results = _texts()
    empty = build_report(comparison, results, base_url=LIVE_BASE_URL, transport=_MetricsOn(nbytes=0))
    assert empty["outcome"] == "blocked_on_host"
    assert empty["reason"] == "metrics_off"
    assert empty["pass_rate"] is None
    assert empty["formal_done"] is False

    missing = build_report(
        comparison, results, base_url=LIVE_BASE_URL, transport=_MetricsOn(metrics_status=404)
    )
    assert missing["reason"] == "metrics_off"
    assert missing["pass_rate"] is None

    owner_transport = _MetricsOn(owned_by="vllm")
    owner = build_report(comparison, results, base_url=LIVE_BASE_URL, transport=owner_transport)
    assert owner["reason"] == "owned_by_mismatch"
    assert owner_transport.calls == ["models"]
    assert owner["formal_done"] is False
    assert owner["pass_rate"] is None
    assert owner["comparison_executed"] is False

    down = build_report(
        comparison, results, base_url=LIVE_BASE_URL, transport=_MetricsOn(model_status=503)
    )
    assert down["reason"] == "service_down"
    assert down["formal_done"] is False
    assert down["pass_rate"] is None


def test_live_capture_records_run_ids_and_stays_not_formal():
    before_comparison = COMPARISON.read_bytes()
    before_results = RESULTS.read_bytes()
    comparison, results = _texts()
    report = build_report(comparison, results, capture=_live())
    assert COMPARISON.read_bytes() == before_comparison
    assert RESULTS.read_bytes() == before_results
    assert report["outcome"] == "live_remeasure_recorded"
    assert report["reason"] == "live_capture"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["formal_soft_ok"] is False
    assert report["soft_ok"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["pass_rate"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["matrix_reused_as_formal"] is False
    assert report["comparison_executed"] is False
    assert report["competitors_started"] is False
    assert report["observation_started"] is False
    assert report["image_verified"] is False
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["pass_rate"] is None
    assert report["w4_3_redone"] is False
    assert report["w4_4_redone"] is False
    assert report["w4_2_redone"] is False
    assert report["history_rewritten"] is False
    assert report["run_ids"]["sglang"]["random"]["perf-benchmark"] == _rid(1)
    assert report["run_ids"]["sglang"]["gsm8k"]["guidellm"] == _rid(4)
    assert report["run_ids"]["vllm"]["random"]["guidellm"] == _rid(6)
    assert report["datasets"] == ["random", "gsm8k"]
    live = report["live"]
    assert live["verdict"] == "live_remeasure_recorded"
    assert live["clear"] == "competitor_random_shared"
    assert live["formal_done"] is False
    assert live["pass_rate"] is None
    assert live["engines"] == ["sglang", "vllm"]
    assert live["competitor_set"] == ["guidellm"]
    assert live["unobserved_metric"] is True
    assert live["explicit_zero_observed"] is False
    assert live["image_verified"] is False
    assert live["comparison_executed"] is False
    assert live["matrix_reused_as_formal"] is False


def test_explicit_zero_metric_is_not_a_zero_pass_rate():
    capture = _live()
    capture["engines"][0]["datasets"][0]["cells"][0]["metrics"] = {"ttft_ms": 0}
    result = record_compare(capture)
    assert result["verdict"] == "live_remeasure_recorded"
    assert result["pass_rate"] is None
    assert result["zero_claim"] is False
    assert result["null_metrics_as_zero"] is False
    assert result["explicit_zero_observed"] is True
    assert result["formal_done"] is False


def test_question_mark_stays_unobserved_and_junk_is_not_coerced_to_zero():
    capture = _live()
    capture["engines"][1]["datasets"][1]["cells"][1] = _cell(
        "guidellm",
        _rid(8),
        integrity="missing",
        missing=["ttft_ms"],
        metrics={"ttft_ms": "?"},
    )
    marked = record_compare(capture)
    assert marked["verdict"] == "live_remeasure_recorded"
    assert marked["pass_rate"] is None
    assert marked["null_metrics_as_zero"] is False
    assert marked["unobserved_metric"] is True
    assert 0 not in marked["run_ids"]["vllm"]["gsm8k"].values()

    capture["engines"][1]["datasets"][1]["cells"][1] = _cell(
        "guidellm",
        _rid(8),
        integrity="missing",
        missing=["ttft_ms"],
        metrics={"ttft_ms": 0},
    )
    zeroed = record_compare(capture)
    assert zeroed["reason"] == "null_metric_is_not_zero"
    assert zeroed["pass_rate"] is None
    assert zeroed["run_ids"] is None
    assert zeroed["formal_done"] is False

    capture["engines"][1]["datasets"][1]["cells"][1] = _cell(
        "guidellm",
        _rid(8),
        integrity="tool_limit",
        metrics={"ttft_ms": "nope"},
    )
    junk = record_compare(capture)
    assert junk["reason"] == "metric_not_number"
    assert junk["pass_rate"] is None
    assert junk["null_metrics_as_zero"] is False


def test_formal_done_pass_rate_and_zero_claim_are_refused():
    done = record_compare(_live(formal_done=True))
    assert done["reason"] == "formal_done_refused"
    assert done["formal_done"] is False
    assert done["pass_rate"] is None
    assert done["run_ids"] is None

    accepted = record_compare(_live(acceptance="accepted"))
    assert accepted["reason"] == "formal_done_refused"
    assert accepted["acceptance"] == "not_yet_accepted"

    eng = record_compare(_live(eng_accepts_formal_soft_ok=True))
    assert eng["reason"] == "formal_done_refused"
    assert eng["formal_soft_ok"] is False

    rate = record_compare(_live(pass_rate=1))
    assert rate["reason"] == "invented_pass_rate"
    assert rate["pass_rate"] is None
    assert rate["formal_done"] is False

    zero_rate = record_compare(_live(pass_rate=0))
    assert zero_rate["reason"] == "invented_pass_rate"
    assert zero_rate["pass_rate"] is None

    claimed = record_compare(_live(zero_pass=True))
    assert claimed["reason"] == "zero_claim_refused"
    assert claimed["zero_claim"] is False

    words = record_compare(_live(conclusion="pass rate is zero"))
    assert words["reason"] == "zero_claim_refused"
    assert words["pass_rate"] is None


def test_published_images_and_run_ids_are_not_this_remasure():
    prior = _live()
    prior["engines"][0]["image_id"] = "sha256:06e4f2ed21afdead"
    assert record_compare(prior)["reason"] == "prior_image_is_not_wave4"

    published = _live()
    published["engines"][1]["image_id"] = "sha256:b5416a515191bdbd"
    assert record_compare(published)["reason"] == "published_image_is_not_wave4"

    missing = _live()
    missing["engines"][0]["image_id"] = "sha256:not-the-wave4-image"
    assert record_compare(missing)["reason"] == "image_prefix_mismatch"

    borrowed = _live()
    borrowed["engines"][1]["image_id"] = "sha256:f832b5c39559aaaa"
    assert record_compare(borrowed)["reason"] == "image_engine_mismatch"

    old = _live()
    old["engines"][0]["datasets"][0]["cells"][0]["run_id"] = "run-w4-not-hex"
    refused = record_compare(old)
    assert refused["reason"] == "wave4_run_id_required"
    assert refused["run_ids"] is None

    published_run = _live()
    published_run["engines"][1]["datasets"][0]["cells"][0]["run_id"] = "run-e81c8ee56e82"
    assert record_compare(published_run)["reason"] == "published_run_is_not_live"


def test_subset_not_in_scope_and_aliases_do_not_invent_a_pass():
    capture = _live()
    for engine in capture["engines"]:
        for dataset in engine["datasets"]:
            dataset["cells"].append(_cell("aiperf", None, integrity="not_in_scope"))
    recorded = record_compare(capture)
    assert recorded["verdict"] == "live_remeasure_recorded"
    assert recorded["competitor_set"] == ["guidellm"]
    assert "aiperf" in recorded["not_in_scope"]["sglang"]["random"]
    assert "aiperf" not in recorded["run_ids"]["sglang"]["random"]
    assert recorded["pass_rate"] is None
    assert recorded["matrix_numbers_invented"] is False

    measured = _live()
    measured["engines"][0]["datasets"][0]["cells"].append(
        _cell("AIPerf", _rid(20), integrity="not_in_scope")
    )
    assert record_compare(measured)["reason"] == "not_in_scope_is_not_measured"

    ours_only = _live()
    ours_only["engines"][0]["datasets"][0]["cells"] = [_cell("perf-benchmark", _rid(1))]
    assert record_compare(ours_only)["reason"] == "competitor_required"

    peer_only = _live()
    peer_only["engines"][0]["datasets"][0]["cells"] = [_cell("vLLM bench", _rid(1))]
    assert record_compare(peer_only)["reason"] == "ours_required"


def test_partial_order_and_one_dataset_do_not_become_the_remasure():
    reversed_engines = _live(engines=list(reversed(_live()["engines"])))
    assert record_compare(reversed_engines)["reason"] == "sglang_then_vllm_required"

    random_only = _live()
    random_only["engines"][0]["datasets"] = random_only["engines"][0]["datasets"][:1]
    assert record_compare(random_only)["reason"] == "shared_dataset_required"

    shared_only = _live()
    shared_only["engines"][0]["datasets"] = shared_only["engines"][0]["datasets"][1:]
    assert record_compare(shared_only)["reason"] == "random_required"

    same = _live()
    same["engines"][1]["datasets"][0]["cells"][1]["run_id"] = _rid(1)
    assert record_compare(same)["reason"] == "distinct_run_ids_required"

    host = record_compare(_live(base_url="http://127.0.0.1:30000"))
    assert host["reason"] == "host_mismatch"
    assert host["pass_rate"] is None

    metrics = _live()
    metrics["engines"][1]["metrics"] = "off"
    assert record_compare(metrics)["reason"] == "metrics_off_is_not_remeasure"

    scope = _live(engine_scope="sglang", engines=_live()["engines"][:1])
    assert record_compare(scope)["reason"] == "eng_scope_required"

    scoped = _live(engine_scope="sglang", scoped_by="eng", engines=_live()["engines"][:1])
    scoped_result = record_compare(scoped)
    assert scoped_result["verdict"] == "live_remeasure_recorded"
    assert scoped_result["engines"] == ["sglang"]
    assert scoped_result["formal_done"] is False
    assert scoped_result["pass_rate"] is None


def test_shared_dataset_alias_and_documented_other():
    aliased = _live()
    aliased["engines"][0]["datasets"][1]["dataset"] = "shared"
    aliased["engines"][0]["datasets"][1]["dataset_id"] = "gsm8k"
    aliased["engines"][1]["datasets"][1]["dataset"] = "shared"
    aliased["engines"][1]["datasets"][1]["dataset_id"] = "gsm8k"
    recorded = record_compare(aliased)
    assert recorded["verdict"] == "live_remeasure_recorded"
    assert recorded["shared_dataset"] == "gsm8k"
    assert recorded["pass_rate"] is None

    other = _live()
    for engine in other["engines"]:
        engine["datasets"][1]["dataset"] = "shared"
        engine["datasets"][1]["dataset_id"] = "other"
        engine["datasets"][1]["documented_as"] = "sharegpt sample both tools load"
    recorded_other = record_compare(other)
    assert recorded_other["verdict"] == "live_remeasure_recorded"
    assert recorded_other["shared_dataset"] == "other"
    assert recorded_other["documented_as"] == "sharegpt sample both tools load"
    assert recorded_other["formal_done"] is False

    blank = _live()
    for engine in blank["engines"]:
        engine["datasets"][1]["dataset"] = "shared"
        engine["datasets"][1]["dataset_id"] = "other"
    assert record_compare(blank)["reason"] == "shared_dataset_not_documented"

    random_shared = _live()
    for engine in random_shared["engines"]:
        engine["datasets"][1]["dataset"] = "shared"
        engine["datasets"][1]["dataset_id"] = "other"
        engine["datasets"][1]["documented_as"] = "random"
    assert record_compare(random_shared)["reason"] == "random_is_not_shared"

    mixed = _live()
    mixed["engines"][1]["datasets"][1]["dataset"] = "shared"
    mixed["engines"][1]["datasets"][1]["dataset_id"] = "other"
    mixed["engines"][1]["datasets"][1]["documented_as"] = "sharegpt sample both tools load"
    assert record_compare(mixed)["reason"] == "dataset_mismatch"


def test_matrix_and_sibling_cards_do_not_close_w4_1():
    published = record_compare(_live(source="soft_ok_matrix"))
    assert published["reason"] == "soft_ok_matrix_is_not_wave4"
    assert published["history_rewritten"] is False
    assert published["matrix_reused_as_formal"] is False
    assert published["pass_rate"] is None
    assert published["formal_done"] is False

    dated = record_compare(_live(source="2026-10-28"))
    assert dated["reason"] == "soft_ok_matrix_is_not_wave4"

    reused = record_compare(_live(reused_matrix=True))
    assert reused["reason"] == "soft_ok_matrix_is_not_wave4"
    assert reused["w4_4_redone"] is False

    redo = record_compare(_live(source="obs_on_off_remeasure"))
    assert redo["reason"] == "w4_3_is_not_competitor_compare"
    assert redo["w4_3_redone"] is False
    assert redo["clear"] == "competitor_random_shared"

    cache = record_compare(_live(source="cache_salt_prefix_dual_run"))
    assert cache["reason"] == "w4_4_is_not_competitor_compare"
    assert cache["w4_4_redone"] is False

    norm = record_compare(_live(source="w4-2"))
    assert norm["reason"] == "w4_2_is_not_this_card"
    assert norm["w4_2_redone"] is False

    estimate = record_compare(_live(source="estimate"))
    assert estimate["reason"] == "estimate_is_not_measured"
    assert estimate["pass_rate"] is None


def test_not_reproduced_keeps_nulls_and_does_not_invent_a_matrix():
    result = record_compare({"source": "live", "not_reproduced": True, "model": "Qwen3.5-4B"})
    assert result["verdict"] == "not_reproduced"
    assert result["formal_done"] is False
    assert result["formal_soft_ok"] is False
    assert result["pass_rate"] is None
    assert result["run_ids"] is None
    assert result["comparison_executed"] is False
    assert result["matrix_reused_as_formal"] is False

    comparison, results = _texts()
    report = build_report(
        comparison,
        results,
        capture={"source": "live", "not_reproduced": True},
    )
    assert report["outcome"] == "not_reproduced"
    assert report["reason"] == "not_reproduced"
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["formal_done"] is False
    assert report["pass_rate"] is None
    assert report["run_ids"] is None

    rated = record_compare({"source": "live", "not_reproduced": True, "pass_rate": 1})
    assert rated["reason"] == "invented_pass_rate"
    assert rated["pass_rate"] is None

    with_engines = record_compare(_live(not_reproduced=True))
    assert with_engines["reason"] == "not_reproduced_has_no_matrix"
    assert with_engines["run_ids"] is None


def test_trailing_slash_on_the_configured_host_is_the_same_host():
    result = record_compare(_live(base_url=LIVE_BASE_URL + "/"))
    assert result["verdict"] == "live_remeasure_recorded"
    assert result["formal_done"] is False
    assert result["base_url"] == LIVE_BASE_URL
    assert result["pass_rate"] is None


def test_mint_run_id_is_wave4_hex_and_does_not_probe():
    first = mint_run_id()
    second = mint_run_id()
    assert RUN_ID_RE.fullmatch(first)
    assert RUN_ID_RE.fullmatch(second)
    assert first != second
    assert first.startswith("run-w4-")
    assert len(first) == len("run-w4-") + 12


def test_local_metrics_endpoint_is_probed_and_does_not_start_a_run():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/v1/models":
                payload = json.dumps(
                    {"data": [{"id": "Qwen3.5-4B", "owned_by": "sglang"}]}
                ).encode()
            elif self.path == "/metrics":
                payload = b"# HELP sglang_test 1\nsglang_test 1\n"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        report = build_report("no matrix", "no matrix", base_url=base)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["metrics_on"] is True
    assert report["service"]["models_http_status"] == 200
    assert report["service"]["metrics_http_status"] == 200
    assert report["service"]["owned_by"] == "sglang"
    assert report["formal_done"] is False
    assert report["pass_rate"] is None
    assert report["comparison_executed"] is False
    assert report["competitors_started"] is False
    assert report["required_host"]["base_url"] == LIVE_BASE_URL
    assert report["required_host"]["executed"] is False
    assert report["service"]["vllm_phase"] == "not_executed"


def test_configured_host_probe_does_not_claim_formal_or_a_pass_rate():
    comparison, results = _texts()
    report = build_report(comparison, results, base_url=LIVE_BASE_URL)
    assert report["formal_done"] is False
    assert report["pass_rate"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["comparison_executed"] is False
    assert report["competitors_started"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["required_host"]["executed"] is False
    assert report["service"]["run_ids"] is None
    assert report["outcome"] in {"blocked_on_host", "live_contrast_not_executed"}
    if report["outcome"] == "blocked_on_host":
        assert report["soft_ok"] is True
        assert report["reason"] in {
            "host_unavailable",
            "service_down",
            "metrics_off",
            "metrics_unreachable",
            "model_mismatch",
            "owned_by_mismatch",
        }
        assert report["reason"] != "no_host_requested"
    else:
        assert report["reason"] == "live_contrast_not_executed"


def test_cli_no_probe_and_capture(tmp_path):
    output = tmp_path / "report.json"
    main(
        [
            "--comparison",
            str(COMPARISON),
            "--results",
            str(RESULTS),
            "--no-probe",
            "--output",
            str(output),
        ]
    )
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["clear"] == "competitor_random_shared"
    assert payload["outcome"] == "blocked_on_host"
    assert payload["reason"] == "no_host_requested"
    assert payload["formal_done"] is False
    assert payload["pass_rate"] is None
    assert payload["zero_claim"] is False
    assert payload["matrix_reused_as_formal"] is False
    assert payload["comparison_executed"] is False
    assert payload["base_url"] is None

    capture_path = tmp_path / "capture.json"
    capture_path.write_text(json.dumps(_live()), encoding="utf-8")
    captured = tmp_path / "captured.json"
    main(
        [
            "--comparison",
            str(COMPARISON),
            "--results",
            str(RESULTS),
            "--no-probe",
            "--capture",
            str(capture_path),
            "--output",
            str(captured),
        ]
    )
    recorded = json.loads(captured.read_text(encoding="utf-8"))
    assert recorded["outcome"] == "live_remeasure_recorded"
    assert recorded["formal_done"] is False
    assert recorded["pass_rate"] is None
    assert recorded["acceptance"] == "not_yet_accepted"


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document or "cf546068" in document
        assert "competitor_random_shared" in document
        assert CLEAR_MEANS in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert "40a91aaf20ca81aebeb0de5f06d46a59" in document
        assert "docker.xuanyuan.run/lmsysorg/sglang:latest" in document
        assert "docker.xuanyuan.run/vllm/vllm-openai:latest" in document
        assert "no_host_requested" in document
        assert "host_unavailable" in document
        assert "live_contrast_not_executed" in document
        assert "not_reproduced" in document
    assert FORMAL_STAMP_TIP in narrative
    assert FORMAL_STAMP_TIP in mapped
    assert LIVE_BASE_URL in narrative
    assert LIVE_BASE_URL in mapped
    assert "f832b5c39559" in narrative
    assert "f832b5c39559" in mapped
    assert "dig HOLD" in lock
    assert "Eng HOLD" in lock
    assert "10963" in lock
    assert "11000" in lock
    assert "盖章：全开" in lock
    assert "W4-1 only" in mapped
    assert "## W4-1 — competitor compare on random and shared datasets, SGLang then vLLM" in mapped
    assert "## W4-4 — cache_salt and alternate prefix on SGLang, then vLLM" in mapped
    assert "## W4-3 — live Observation on/off remeasure with metrics on" in mapped
    w4_4 = W4_4_MODULE.read_text(encoding="utf-8")
    assert 'CLEAR = "cache_salt_prefix_dual_run"' in w4_4
    assert "competitor_random_shared" not in w4_4
    assert "competitor_random_shared" not in W4_4_LOCK.read_text(encoding="utf-8")
    assert "competitor_random_shared" not in W4_3_LOCK.read_text(encoding="utf-8")


def test_local_evidence_notes_record_soft_ok_when_present():
    _require_local_evidence("README.md", "run-id-minting.md")
    minting = (EVIDENCE / "run-id-minting.md").read_text(encoding="utf-8")
    assert "run-w4-" in minting
    assert "token_hex" in minting
    assert "formal_done" in (EVIDENCE / "README.md").read_text(encoding="utf-8")


def test_committed_soft_ok_evidence_matches_no_probe():
    _require_local_evidence("soft-ok-no-host.json")
    comparison, results = _texts()
    report = build_report(comparison, results)
    payload = json.loads((EVIDENCE / "soft-ok-no-host.json").read_text(encoding="utf-8"))
    assert payload == report
    assert payload["clear"] == "competitor_random_shared"
    assert payload["outcome"] == "blocked_on_host"
    assert payload["reason"] == "no_host_requested"
    assert payload["formal_done"] is False
    assert payload["pass_rate"] is None
    assert payload["matrix_reused_as_formal"] is False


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
    assert counts["core"] == 10963
    assert counts["core"] <= SOFT_LIMIT
    assert counts["core"] <= 11000
    assert counts["core"] - baseline["core"] == 0


def test_published_history_files_are_not_rewritten():
    before_comparison = COMPARISON.read_bytes()
    before_results = RESULTS.read_bytes()
    build_report(
        before_comparison.decode("utf-8"),
        before_results.decode("utf-8"),
        capture=_live(formal_done=True),
    )
    assert COMPARISON.read_bytes() == before_comparison
    assert RESULTS.read_bytes() == before_results


def test_passed_cell_with_a_missing_field_is_not_a_pass():
    capture = _live()
    capture["engines"][0]["datasets"][0]["cells"][0] = _cell(
        "perf-benchmark",
        _rid(1),
        missing=["ttft_ms"],
        metrics={"ttft_ms": None},
    )
    refused = record_compare(capture)
    assert refused["reason"] == "missing_is_not_pass"
    assert refused["pass_rate"] is None
    assert refused["formal_done"] is False
