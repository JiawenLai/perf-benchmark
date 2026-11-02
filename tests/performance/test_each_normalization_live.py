"""W4-2: each-normalization live remasure. Soft-OK is not Formal."""

import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from benchmarks.each_normalization_live import (
    CARD,
    CATALOG,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    FORMAL_STAMP_TIP,
    HONESTY_CONTEXT,
    HONESTY_FAIL,
    HONESTY_INDETERMINATE,
    HONESTY_PASSED,
    HONESTY_TEMPLATE,
    HONESTY_UNSUPPORTED,
    IMAGE_PREFIX,
    LIVE_BASE_URL,
    MATRIX_MODULE,
    PARENT_TIP,
    PRIOR_IMAGE_PREFIX,
    RUN_ID_RE,
    TIP,
    TIP_MOVE,
    VLLM_IMAGE_PREFIX,
    VLLM_IMAGE_REPO,
    WAVE,
    adapt_matrix_row,
    build_report,
    catalog_plugins,
    main,
    mint_run_id,
    record_remasure,
)


ROOT = Path(__file__).resolve().parents[2]
NORMALIZATION = ROOT / "benchmarks/real_serving_validation_2026_10_28/normalization_results.md"
COMPARISON = (
    ROOT / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
RESULTS = ROOT / "benchmarks/real_serving_validation_2026_10_28/RESULTS.md"
MATRIX = ROOT / MATRIX_MODULE
LOCK = ROOT / "researchy/ac-lock-2026-11-01-w4-2-each-normalization-live.md"
NARRATIVE = ROOT / "docs/research/each-normalization-live-2026-11-01.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
EVIDENCE = ROOT / "qa/w4-2-each-normalization-live"
MODULE = ROOT / "benchmarks/each_normalization_live.py"
LOCK_SHA256 = "a07818e888185f144eeba962577064b4d7dea6d1be37eab1bc1bf657be52edc5"
SCOPE = (
    "gsm8k",
    "embedding",
    "openai-messages",
    "agentx",
    "openai-responses",
    "rerank",
)


def _require_local_evidence(*names: str) -> None:
    missing = [name for name in names if not (EVIDENCE / name).is_file()]
    if not missing:
        return
    rel = EVIDENCE.relative_to(ROOT).as_posix()
    listed = ", ".join(f"{rel}/{name}" for name in missing)
    pytest.skip(f"local QA evidence is not in this checkout: {listed}")


def _rid(number):
    return f"run-w4-{number:012x}"


def _plugin(name, number, honesty="passed", **extra):
    row = {"plugin": name, "honesty": honesty, "run_id": _rid(number)}
    row.update(extra)
    return row


def _scoped_plugins(start):
    labels = {
        "gsm8k": HONESTY_PASSED,
        "embedding": HONESTY_UNSUPPORTED,
        "openai-messages": HONESTY_TEMPLATE,
        "agentx": HONESTY_CONTEXT,
        "openai-responses": HONESTY_INDETERMINATE,
        "rerank": HONESTY_FAIL,
    }
    return [_plugin(name, start + index, labels[name]) for index, name in enumerate(SCOPE)]


def _engine(engine, image_id, plugins, **extra):
    repo = "docker.xuanyuan.run/lmsysorg/sglang:latest" if engine == "sglang" else VLLM_IMAGE_REPO
    row = {
        "engine": engine,
        "image_repo": repo,
        "image_id": image_id,
        "owned_by": engine,
        "metrics": "on",
        "plugins": plugins,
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
        "concurrency": 1,
        "output_cap": 32,
        "eos": "natural",
        "metric_window": "standard",
        "plugin_scope": list(SCOPE),
        "scoped_by": "eng",
        "engines": [
            _engine("sglang", "sha256:f832b5c39559abcdef", _scoped_plugins(1)),
            _engine("vllm", "sha256:wave4vllmdeadbeef", _scoped_plugins(101)),
        ],
    }
    capture.update(overrides)
    return capture


def _full(**overrides):
    names = list(CATALOG)
    capture = _live(
        plugin_scope=None,
        scoped_by=None,
        engines=[
            _engine(
                "sglang",
                "sha256:f832b5c39559abcdef",
                [_plugin(name, index + 1) for index, name in enumerate(names)],
            ),
            _engine(
                "vllm",
                "sha256:wave4vllmdeadbeef",
                [_plugin(name, index + 1001) for index, name in enumerate(names)],
            ),
        ],
    )
    capture.pop("plugin_scope", None)
    capture.pop("scoped_by", None)
    capture.update(overrides)
    return capture


def _texts():
    return (
        NORMALIZATION.read_text(encoding="utf-8"),
        COMPARISON.read_text(encoding="utf-8"),
        RESULTS.read_text(encoding="utf-8"),
    )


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


def test_lock_bytes_match_the_uploaded_pin():
    data = LOCK.read_bytes()
    assert hashlib.sha256(data).hexdigest() == LOCK_SHA256
    text = data.decode("utf-8")
    assert text.split("## Out of scope\n", 1)[1].startswith("\ndig HOLD ")
    assert "Dig HOLD" not in text
    assert (
        "```bash\n"
        "uv run pytest tests/performance/ tests/core/test_code_size.py -q\n"
        "uv lock --check\n"
    ) in text
    upload = Path(
        "/home/ubuntu/.cursor/projects/workspace/uploads/"
        "ac-lock-2026-11-01-w4-2-each-normalization-live_8c7c.md"
    )
    if upload.is_file():
        assert data == upload.read_bytes()


def test_default_report_is_no_host_requested_and_does_not_close_formal():
    normalization, comparison, results = _texts()
    report = build_report(normalization, comparison, results)
    assert report["card"] == CARD == "W4-2"
    assert report["wave"] == WAVE == "W4-2"
    assert report["tip"] == TIP == "c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d"
    assert report["parent_tip"] == PARENT_TIP == "cf546068dbeaa6587674fd0472e17a6f8b5c81d2"
    assert report["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert FORMAL_STAMP_TIP == "0f3df1030814ebb73d1fb91023fa666712b03531"
    assert report["tip_move"] == TIP_MOVE == "after #120"
    assert report["formal_stamp"] == "Wave-4 OPEN"
    assert report["clear"] == CLEAR == "each_normalization_live"
    assert report["clear_means"] == CLEAR_MEANS
    assert "Formal Soft-OK" in CLEAR_MEANS
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert "claim 43/43" in CLEAR_DOES_NOT_MEAN
    assert "no_host_requested alone" in CLEAR_DOES_NOT_MEAN
    assert "Soft-OK normalization tables alone" in CLEAR_DOES_NOT_MEAN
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
    assert report["claimed_43_of_43"] is False
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["matrix_reused_as_formal"] is False
    assert report["historical_table_is_formal_proof"] is False
    assert report["normalization_executed"] is False
    assert report["matrix_started"] is False
    assert report["metrics_on"] is False
    assert report["image_verified"] is False
    assert report["w4_1_redone"] is False
    assert report["w4_3_redone"] is False
    assert report["w4_4_redone"] is False
    assert report["dig_hold"] is True
    assert report["scope"] == "W4-2"
    assert report["history_present"] is True
    assert report["history_rewritten"] is False
    assert report["normalization_tables_rewritten"] is False
    assert report["live"] is None
    assert report["run_ids"] is None
    assert report["catalog"] == list(CATALOG)
    assert report["catalog_size"] == len(CATALOG)
    assert report["catalog_size"] > 0
    assert report["configured_sglang_image_prefix"] == IMAGE_PREFIX == "f832b5c39559"
    assert report["configured_vllm_image_prefix"] is VLLM_IMAGE_PREFIX is None
    assert report["configured_vllm_image_repo"] == VLLM_IMAGE_REPO
    assert report["prior_image_prefix"] == PRIOR_IMAGE_PREFIX == "06e4f2ed21af"
    assert report["engine_order"] == ["sglang", "vllm"]
    assert report["live_base_url"] == LIVE_BASE_URL
    assert report["run_id_pattern"] == "run-w4-<12 lowercase hex>"
    assert report["evidence_dir"] == "qa/w4-2-each-normalization-live"
    check = report["required_host"]
    assert check["role"] == "required_not_measured"
    assert check["kind"] == "windows_docker_formal_sglang_then_vllm"
    assert check["executed"] is False
    assert check["measured"] is False
    assert check["formal_done"] is False
    assert check["pass_rate"] is None
    assert check["claimed_43_of_43"] is False
    assert check["order"] == ["sglang", "vllm"]
    assert check["plugins"] == list(CATALOG)
    assert check["sglang"]["image_repo"] == "docker.xuanyuan.run/lmsysorg/sglang:latest"
    assert check["vllm"]["image_repo"] == VLLM_IMAGE_REPO
    assert check["vllm"]["image_prefix"] is None
    assert report["service"]["reason"] == "no_host_requested"
    assert report["service"]["formal_done"] is False
    assert report["service"]["pass_rate"] is None
    assert report["service"]["claimed_43_of_43"] is False
    assert report["service"]["run_ids"] is None
    assert report["service"]["normalization_executed"] is False
    assert report["service"]["matrix_started"] is False
    assert report["service"]["vllm_phase"] == "not_executed"
    assert "probed_at" not in report["service"]
    for item in (
        "W4-1 redo",
        "W4-3 redo",
        "W4-4 redo",
        "dig",
        "homepage",
        "alloy",
        "codex residual",
        "43/43",
    ):
        assert item in report["excluded"]


def test_citations_name_w4_2_and_leave_history_in_place():
    report = build_report("no table", "no table", "no table")
    citations = report["citations"]
    assert citations["tip"] == TIP
    assert citations["parent_tip"] == PARENT_TIP
    assert citations["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert citations["notion"].endswith("40a91aaf20ca8149acd4d1851888f654")
    assert citations["epic"].endswith("40a91aaf20ca817ba41ce41ba6e5d6db")
    assert citations["lock"].endswith("ac-lock-2026-11-01-w4-2-each-normalization-live.md")
    assert citations["w4_1_lock"].endswith("ac-lock-2026-11-01-w4-1-competitor-random-shared.md")
    assert citations["w4_3_lock"].endswith("ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md")
    assert citations["w4_4_lock"].endswith("ac-lock-2026-11-01-w4-4-cache-salt-prefix.md")
    assert citations["normalization_results"].endswith("normalization_results.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["results"].endswith("RESULTS.md")
    assert citations["matrix"] == MATRIX_MODULE
    assert citations["narrative"].endswith("each-normalization-live-2026-11-01.md")
    assert citations["evidence"] == "qa/w4-2-each-normalization-live"
    assert citations["sglang_image_prefix"] == "f832b5c39559"
    assert citations["vllm_image_prefix"] is None
    assert citations["catalog_size"] == len(CATALOG)
    for path in (
        LOCK,
        NARRATIVE,
        MAP,
        MATRIX,
        NORMALIZATION,
        COMPARISON,
        RESULTS,
    ):
        assert path.is_file(), path
    assert report["history_present"] is False
    text = MODULE.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "from perf_benchmark" not in text
    assert "normalization_matrix import" not in text
    assert catalog_plugins() == CATALOG


def test_catalog_matches_the_registered_normalization_plugins():
    from perf_benchmark.plugins import create_registry

    registered = tuple(create_registry().names("normalization"))
    assert set(CATALOG) == set(registered)
    assert len(CATALOG) == len(registered)
    assert "gsm8k" in CATALOG
    assert "tokenize-prompt" in CATALOG


def test_unreachable_host_is_distinct_from_no_host_requested():
    normalization, comparison, results = _texts()
    report = build_report(
        normalization, comparison, results, base_url=LIVE_BASE_URL, transport=_Down()
    )
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "host_unavailable"
    assert report["reason"] != "no_host_requested"
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["formal_done"] is False
    assert report["formal_soft_ok"] is False
    assert report["pass_rate"] is None
    assert report["claimed_43_of_43"] is False
    assert report["run_ids"] is None
    assert report["normalization_executed"] is False
    assert report["matrix_started"] is False
    assert report["required_host"]["executed"] is False
    assert report["service"]["target"] == LIVE_BASE_URL
    assert report["service"]["probe_result"]["models"] == "TimeoutError"
    assert report["service"]["probed_at"].endswith("+00:00")
    assert report["no_host_requested_is_host_unavailable"] is False


def test_metrics_on_does_not_launch_the_matrix_or_invent_a_pass_rate():
    transport = _MetricsOn()
    normalization, comparison, results = _texts()
    report = build_report(
        normalization, comparison, results, base_url=LIVE_BASE_URL, transport=transport
    )
    assert transport.calls == ["models", "metrics"]
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["reason"] == "live_contrast_not_executed"
    assert report["service"]["probed_engine"] == "sglang"
    assert report["service"]["vllm_phase"] == "not_executed"
    assert report["metrics_on"] is True
    assert report["formal_done"] is False
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["pass_rate"] is None
    assert report["claimed_43_of_43"] is False
    assert report["run_ids"] is None
    assert report["normalization_executed"] is False
    assert report["matrix_started"] is False
    assert report["required_host"]["executed"] is False


def test_service_down_metrics_off_and_model_mismatches_stay_unmeasured():
    normalization, comparison, results = _texts()
    empty = build_report(
        normalization, comparison, results, base_url=LIVE_BASE_URL, transport=_MetricsOn(nbytes=0)
    )
    assert empty["outcome"] == "blocked_on_host"
    assert empty["reason"] == "metrics_off"
    assert empty["formal_done"] is False
    assert empty["pass_rate"] is None

    missing = build_report(
        normalization,
        comparison,
        results,
        base_url=LIVE_BASE_URL,
        transport=_MetricsOn(metrics_status=404),
    )
    assert missing["reason"] == "metrics_off"

    owner = build_report(
        normalization,
        comparison,
        results,
        base_url=LIVE_BASE_URL,
        transport=_MetricsOn(owned_by="vllm"),
    )
    assert owner["reason"] == "owned_by_mismatch"
    assert owner["formal_done"] is False
    assert owner["normalization_executed"] is False

    down = build_report(
        normalization,
        comparison,
        results,
        base_url=LIVE_BASE_URL,
        transport=_MetricsOn(model_status=503),
    )
    assert down["reason"] == "service_down"
    assert down["formal_done"] is False
    assert down["pass_rate"] is None
    assert down["claimed_43_of_43"] is False


def test_scoped_capture_keeps_honesty_labels_and_does_not_close_formal():
    before_normalization = NORMALIZATION.read_bytes()
    before_comparison = COMPARISON.read_bytes()
    before_results = RESULTS.read_bytes()
    normalization, comparison, results = _texts()
    report = build_report(normalization, comparison, results, capture=_live())
    assert NORMALIZATION.read_bytes() == before_normalization
    assert COMPARISON.read_bytes() == before_comparison
    assert RESULTS.read_bytes() == before_results
    assert report["outcome"] == "live_remeasure_recorded"
    assert report["reason"] == "live_capture"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["formal_soft_ok"] is False
    assert report["soft_ok"] is False
    assert report["soft_ok_label"] is None
    assert report["pass_rate"] is None
    assert report["claimed_43_of_43"] is False
    assert report["normalization_executed"] is False
    assert report["matrix_started"] is False
    assert report["matrix_reused_as_formal"] is False
    assert report["historical_table_is_formal_proof"] is False
    assert report["history_rewritten"] is False
    assert report["required_host"]["executed"] is False
    assert report["w4_1_redone"] is False
    assert report["w4_3_redone"] is False
    assert report["w4_4_redone"] is False
    live = report["live"]
    assert live["verdict"] == "live_remeasure_recorded"
    assert live["formal_done"] is False
    assert live["pass_rate"] is None
    assert live["claimed_43_of_43"] is False
    assert live["engines"] == ["sglang", "vllm"]
    assert live["same_condition"]["concurrency"] == 1
    assert live["same_condition"]["output_cap"] == 32
    assert live["same_condition"]["eos"] == "natural"
    assert live["same_condition"]["metric_window"] == "standard"
    assert live["honesty"]["sglang"]["gsm8k"] == HONESTY_PASSED
    assert live["honesty"]["sglang"]["embedding"] == HONESTY_UNSUPPORTED
    assert live["honesty"]["sglang"]["openai-messages"] == HONESTY_TEMPLATE
    assert live["honesty"]["sglang"]["agentx"] == HONESTY_CONTEXT
    assert live["honesty"]["sglang"]["openai-responses"] == HONESTY_INDETERMINATE
    assert live["honesty"]["vllm"]["rerank"] == HONESTY_FAIL
    assert live["honesty_counts"]["sglang"][HONESTY_TEMPLATE] == 1
    assert live["honesty_counts"]["sglang"][HONESTY_PASSED] == 1
    assert live["unobserved_metric"] is True
    assert live["run_ids"]["sglang"]["gsm8k"] == _rid(1)
    assert live["run_ids"]["vllm"]["rerank"] == _rid(106)
    assert "embedding" not in live["not_in_scope"]["sglang"]
    assert "aya" in live["not_in_scope"]["sglang"]
    assert live["catalog_size"] == len(CATALOG)
    for name in live["not_in_scope"]["sglang"]:
        assert name not in live["run_ids"]["sglang"]


def test_full_catalog_capture_does_not_claim_43_of_43():
    recorded = record_remasure(_full())
    assert recorded["verdict"] == "live_remeasure_recorded"
    assert recorded["formal_done"] is False
    assert recorded["pass_rate"] is None
    assert recorded["claimed_43_of_43"] is False
    assert recorded["historical_table_is_formal_proof"] is False
    assert recorded["normalization_executed"] is False
    assert set(recorded["run_ids"]["sglang"]) == set(CATALOG)
    assert set(recorded["run_ids"]["vllm"]) == set(CATALOG)
    assert recorded["honesty_counts"]["sglang"][HONESTY_PASSED] == len(CATALOG)
    assert recorded["not_in_scope"]["sglang"] == []
    assert recorded["catalog_size"] == len(CATALOG)


def test_honesty_aliases_stay_labels_and_pass_is_not_coerced():
    capture = _live()
    capture["engines"][0]["plugins"][2]["honesty"] = "template-limit"
    capture["engines"][1]["plugins"][2]["honesty"] = "template-limit"
    recorded = record_remasure(capture)
    assert recorded["verdict"] == "live_remeasure_recorded"
    assert recorded["honesty"]["sglang"]["openai-messages"] == HONESTY_TEMPLATE
    assert recorded["pass_rate"] is None
    assert recorded["claimed_43_of_43"] is False

    historical = _live()
    historical["engines"][0]["plugins"][0]["honesty"] = "PASS"
    refused = record_remasure(historical)
    assert refused["reason"] == "honesty_not_in_contract"
    assert refused["formal_done"] is False
    assert refused["pass_rate"] is None
    assert refused["claimed_43_of_43"] is False


def test_missing_on_a_passed_plugin_is_not_a_pass_and_null_is_not_zero():
    capture = _live()
    capture["engines"][0]["plugins"][0]["missing"] = ["usage"]
    refused = record_remasure(capture)
    assert refused["reason"] == "missing_is_not_pass"
    assert refused["pass_rate"] is None
    assert refused["formal_done"] is False

    labeled = _live()
    labeled["engines"][0]["plugins"][1]["missing"] = ["usage"]
    labeled["engines"][0]["plugins"][1]["metrics"] = {"usage": None}
    labeled["engines"][1]["plugins"][1]["missing"] = ["usage"]
    labeled["engines"][1]["plugins"][1]["metrics"] = {"usage": None}
    kept = record_remasure(labeled)
    assert kept["verdict"] == "live_remeasure_recorded"
    assert kept["honesty"]["sglang"]["embedding"] == HONESTY_UNSUPPORTED
    assert kept["pass_rate"] is None
    assert kept["null_metrics_as_zero"] is False
    assert kept["unobserved_metric"] is True

    zeroed = _live()
    zeroed["engines"][0]["plugins"][1]["missing"] = ["usage"]
    zeroed["engines"][0]["plugins"][1]["metrics"] = {"usage": 0}
    assert record_remasure(zeroed)["reason"] == "null_metric_is_not_zero"


def test_formal_done_pass_rate_and_43_of_43_are_refused():
    done = record_remasure(_live(formal_done=True))
    assert done["reason"] == "formal_done_refused"
    assert done["formal_done"] is False
    assert done["pass_rate"] is None
    assert done["run_ids"] is None

    accepted = record_remasure(_live(acceptance="accepted"))
    assert accepted["reason"] == "formal_done_refused"
    assert accepted["acceptance"] == "not_yet_accepted"

    eng = record_remasure(_live(eng_accepts_formal_soft_ok=True))
    assert eng["reason"] == "formal_done_refused"
    assert eng["formal_soft_ok"] is False

    rate = record_remasure(_live(pass_rate=1))
    assert rate["reason"] == "invented_pass_rate"
    assert rate["pass_rate"] is None

    zero_rate = record_remasure(_live(pass_rate=0))
    assert zero_rate["reason"] == "invented_pass_rate"

    claimed = record_remasure(_live(claim_43_of_43=True))
    assert claimed["reason"] == "claim_43_of_43_refused"
    assert claimed["claimed_43_of_43"] is False
    assert claimed["formal_done"] is False

    words = record_remasure(_live(conclusion="the table is 43/43"))
    assert words["reason"] == "claim_43_of_43_refused"
    assert words["pass_rate"] is None

    summary = record_remasure(_live(passed_count=43))
    assert summary["reason"] == "claim_43_of_43_refused"
    assert summary["claimed_43_of_43"] is False

    other_summary = record_remasure(_live(pass_count=6))
    assert other_summary["reason"] == "invented_pass_rate"

    zero_words = record_remasure(_live(conclusion="pass rate is zero"))
    assert zero_words["reason"] == "zero_claim_refused"
    assert zero_words["zero_claim"] is False


def test_history_sources_and_sibling_cards_do_not_close_w4_2():
    published = record_remasure(_live(source="normalization_results"))
    assert published["reason"] == "soft_ok_normalization_is_not_wave4"
    assert published["matrix_reused_as_formal"] is False
    assert published["history_rewritten"] is False
    assert published["formal_done"] is False
    assert published["pass_rate"] is None
    assert published["claimed_43_of_43"] is False

    dated = record_remasure(_live(source="2026-10-28"))
    assert dated["reason"] == "soft_ok_normalization_is_not_wave4"

    prepared = record_remasure(_live(source="prepared_only"))
    assert prepared["reason"] == "prepared_only_is_not_live"
    assert prepared["formal_done"] is False

    reused = record_remasure(_live(reused_normalization_table=True))
    assert reused["reason"] == "soft_ok_normalization_is_not_wave4"

    matrix = record_remasure(_live(source="soft_ok_matrix"))
    assert matrix["reason"] == "soft_ok_normalization_is_not_wave4"

    stitched = record_remasure(_live(source="stitched"))
    assert stitched["reason"] == "stitched_history_is_not_formal"
    assert stitched["claimed_43_of_43"] is False

    competitor = record_remasure(_live(source="competitor_random_shared"))
    assert competitor["reason"] == "w4_1_is_not_this_card"
    assert competitor["w4_1_redone"] is False

    obs = record_remasure(_live(source="obs_on_off_remeasure"))
    assert obs["reason"] == "w4_3_is_not_this_card"
    assert obs["w4_3_redone"] is False

    cache = record_remasure(_live(source="cache_salt_prefix_dual_run"))
    assert cache["reason"] == "w4_4_is_not_this_card"
    assert cache["w4_4_redone"] is False

    dig = record_remasure(_live(source="dig"))
    assert dig["reason"] == "out_of_scope"
    assert dig["formal_done"] is False


def test_published_images_and_run_ids_are_not_this_remasure():
    prior = _live()
    prior["engines"][0]["image_id"] = "sha256:06e4f2ed21afdead"
    assert record_remasure(prior)["reason"] == "prior_image_is_not_wave4"

    published = _live()
    published["engines"][1]["image_id"] = "sha256:b5416a515191bdbd"
    assert record_remasure(published)["reason"] == "published_image_is_not_wave4"

    missing = _live()
    missing["engines"][0]["image_id"] = "sha256:not-the-wave4-image"
    assert record_remasure(missing)["reason"] == "image_prefix_mismatch"

    borrowed = _live()
    borrowed["engines"][1]["image_id"] = "sha256:f832b5c39559aaaa"
    assert record_remasure(borrowed)["reason"] == "image_engine_mismatch"

    old = _live()
    old["engines"][0]["plugins"][0]["run_id"] = "run-w4-not-hex"
    assert record_remasure(old)["reason"] == "wave4_run_id_required"

    published_run = _live()
    published_run["engines"][0]["plugins"][0]["run_id"] = "run-849b63ad58fa"
    refused = record_remasure(published_run)
    assert refused["reason"] == "published_run_is_not_live"
    assert refused["run_ids"] is None
    assert refused["claimed_43_of_43"] is False


def test_scope_order_and_same_condition_keys():
    reversed_engines = _live(engines=list(reversed(_live()["engines"])))
    assert record_remasure(reversed_engines)["reason"] == "sglang_then_vllm_required"

    dropped = _live()
    dropped["engines"][0]["plugins"] = dropped["engines"][0]["plugins"][:-1]
    assert record_remasure(dropped)["reason"] == "plugin_missing"

    outside = _live()
    outside["engines"][0]["plugins"].append(_plugin("aya", 50))
    outside["engines"][1]["plugins"].append(_plugin("aya", 150))
    assert record_remasure(outside)["reason"] == "plugin_outside_scope"

    unlabeled = _live(plugin_scope=list(SCOPE))
    unlabeled.pop("scoped_by")
    assert record_remasure(unlabeled)["reason"] == "eng_scope_required"

    single = _live(engine_scope="sglang", engines=_live()["engines"][:1])
    assert record_remasure(single)["verdict"] == "live_remeasure_recorded"
    assert record_remasure(single)["engines"] == ["sglang"]
    assert record_remasure(single)["formal_done"] is False
    assert record_remasure(single)["pass_rate"] is None

    bare_engine = _live(engine_scope="sglang", scoped_by=None, engines=_live()["engines"][:1])
    assert record_remasure(bare_engine)["reason"] == "eng_scope_required"

    same = _live()
    same["engines"][1]["plugins"][0]["run_id"] = _rid(1)
    assert record_remasure(same)["reason"] == "distinct_run_ids_required"

    host = record_remasure(_live(base_url="http://127.0.0.1:30000"))
    assert host["reason"] == "host_mismatch"
    assert host["pass_rate"] is None

    cap = record_remasure(_live(output_cap=0))
    assert cap["reason"] == "output_cap_required"
    assert cap["formal_done"] is False

    eos = record_remasure(_live(eos="43/43"))
    assert eos["reason"] == "claim_43_of_43_refused"

    window = record_remasure(_live(metric_window=""))
    assert window["reason"] == "metric_window_required"

    mismatch = _live()
    mismatch["engines"][1]["concurrency"] = 8
    assert record_remasure(mismatch)["reason"] == "same_condition_mismatch"

    unknown = record_remasure(_live(plugin_scope=["not-a-plugin"]))
    assert unknown["reason"] == "plugin_not_in_catalog"


def test_not_reproduced_keeps_nulls():
    result = record_remasure(
        {
            "source": "live",
            "not_reproduced": True,
            "model": "Qwen3.5-4B",
            "concurrency": 1,
            "output_cap": 32,
            "eos": "natural",
            "metric_window": "standard",
        }
    )
    assert result["verdict"] == "not_reproduced"
    assert result["formal_done"] is False
    assert result["pass_rate"] is None
    assert result["claimed_43_of_43"] is False
    assert result["run_ids"] is None
    assert result["normalization_executed"] is False

    normalization, comparison, results = _texts()
    report = build_report(
        normalization,
        comparison,
        results,
        capture={"source": "live", "not_reproduced": True},
    )
    assert report["outcome"] == "not_reproduced"
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["formal_done"] is False
    assert report["pass_rate"] is None

    rated = record_remasure({"source": "live", "not_reproduced": True, "pass_rate": 1})
    assert rated["reason"] == "invented_pass_rate"

    with_plugins = record_remasure(_live(not_reproduced=True))
    assert with_plugins["reason"] == "not_reproduced_has_no_plugins"
    assert with_plugins["run_ids"] is None


def test_adapt_matrix_row_pairs_with_the_matrix_and_refuses_history():
    matrix = MATRIX.read_text(encoding="utf-8")
    assert 'return {"status": "prepared_only"' in matrix or '"status": "prepared_only"' in matrix
    assert 'result["status"] = "unsupported_context"' in matrix
    assert '"passed"' in matrix and '"failed"' in matrix

    cell, reason = adapt_matrix_row({"plugin": "gsm8k", "status": "passed", "run_id": _rid(7)})
    assert reason is None
    assert cell == {"plugin": "gsm8k", "honesty": "passed", "run_id": _rid(7), "missing": []}

    failed, fail_reason = adapt_matrix_row(
        {
            "plugin": "openai-messages",
            "status": "failed",
            "honesty": "template-limit",
            "run_id": _rid(8),
            "missing": ["usage"],
        }
    )
    assert fail_reason is None
    assert failed["honesty"] == HONESTY_TEMPLATE
    assert failed["missing"] == ["usage"]

    context, context_reason = adapt_matrix_row(
        {"plugin": "agentx", "status": "unsupported_context", "run_id": _rid(9)}
    )
    assert context_reason is None
    assert context["honesty"] == HONESTY_CONTEXT

    upgraded, upgrade_reason = adapt_matrix_row(
        {"plugin": "embedding", "status": "failed", "honesty": "passed", "run_id": _rid(10)}
    )
    assert upgraded is None
    assert upgrade_reason == "fail_is_not_pass"

    prepared_cell, prepared_reason = adapt_matrix_row(
        {"plugin": "gsm8k", "status": "prepared_only", "inference_verified": False}
    )
    assert prepared_cell is None
    assert prepared_reason == "prepared_only_is_not_live"

    old, old_reason = adapt_matrix_row(
        {"plugin": "embedding", "status": "failed", "run_id": "run-849b63ad58fa"}
    )
    assert old is None
    assert old_reason == "published_run_is_not_live"

    historical, historical_reason = adapt_matrix_row(
        {"plugin": "gsm8k", "status": "passed", "run_id": _rid(11), "source": "2026-10-28"}
    )
    assert historical is None
    assert historical_reason == "soft_ok_normalization_is_not_wave4"


def test_mint_run_id_is_wave4_hex_and_does_not_probe():
    first = mint_run_id()
    second = mint_run_id()
    assert RUN_ID_RE.fullmatch(first)
    assert RUN_ID_RE.fullmatch(second)
    assert first != second
    assert first.startswith("run-w4-")
    assert len(first) == len("run-w4-") + 12


def test_local_metrics_endpoint_is_probed_and_does_not_start_a_matrix():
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
        report = build_report("no table", "no table", "no table", base_url=base)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["metrics_on"] is True
    assert report["service"]["models_http_status"] == 200
    assert report["service"]["metrics_http_status"] == 200
    assert report["formal_done"] is False
    assert report["pass_rate"] is None
    assert report["claimed_43_of_43"] is False
    assert report["normalization_executed"] is False
    assert report["matrix_started"] is False
    assert report["required_host"]["base_url"] == LIVE_BASE_URL
    assert report["required_host"]["executed"] is False
    assert report["service"]["vllm_phase"] == "not_executed"


def test_cli_no_probe_and_capture(tmp_path):
    output = tmp_path / "report.json"
    main(
        [
            "--normalization",
            str(NORMALIZATION),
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
    assert payload["clear"] == "each_normalization_live"
    assert payload["outcome"] == "blocked_on_host"
    assert payload["reason"] == "no_host_requested"
    assert payload["formal_done"] is False
    assert payload["pass_rate"] is None
    assert payload["claimed_43_of_43"] is False
    assert payload["normalization_executed"] is False
    assert payload["base_url"] is None

    capture_path = tmp_path / "capture.json"
    capture_path.write_text(json.dumps(_live()), encoding="utf-8")
    captured = tmp_path / "captured.json"
    main(
        [
            "--normalization",
            str(NORMALIZATION),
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
    assert recorded["claimed_43_of_43"] is False
    assert recorded["acceptance"] == "not_yet_accepted"


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document or "c081f5e8" in document
        assert "each_normalization_live" in document
        assert CLEAR_MEANS in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert "40a91aaf20ca8149acd4d1851888f654" in document
        assert "docker.xuanyuan.run/lmsysorg/sglang:latest" in document
        assert "docker.xuanyuan.run/vllm/vllm-openai:latest" in document
        assert "no_host_requested" in document
        assert "host_unavailable" in document
        assert "live_contrast_not_executed" in document
        assert "not_reproduced" in document
        assert "service_down" in document
        assert "template_limit" in document or "template-limit" in document
        assert "context_exceed" in document or "context-exceed" in document
    assert FORMAL_STAMP_TIP in narrative
    assert FORMAL_STAMP_TIP in mapped
    assert LIVE_BASE_URL in narrative
    assert LIVE_BASE_URL in mapped
    assert "f832b5c39559" in narrative
    assert "f832b5c39559" in mapped
    assert "dig HOLD" in lock
    assert "10963" in lock
    assert "11000" in lock
    assert "盖章：全开" in lock
    assert "W4-2 only" in mapped
    assert "## W4-2 — each normalization plugin on the live host, SGLang then vLLM" in mapped
    assert "## W4-1 — competitor compare on random and shared datasets, SGLang then vLLM" in mapped


def test_local_evidence_notes_record_soft_ok_when_present():
    _require_local_evidence("README.md", "run-id-minting.md")
    minting = (EVIDENCE / "run-id-minting.md").read_text(encoding="utf-8")
    assert "run-w4-" in minting
    assert "token_hex" in minting
    readme = (EVIDENCE / "README.md").read_text(encoding="utf-8")
    assert "formal_done" in readme
    assert "no_host_requested" in readme
    assert "Soft-OK" in readme


def test_committed_soft_ok_evidence_matches_no_probe():
    _require_local_evidence("soft-ok-no-host.json")
    normalization, comparison, results = _texts()
    report = build_report(normalization, comparison, results)
    payload = json.loads((EVIDENCE / "soft-ok-no-host.json").read_text(encoding="utf-8"))
    assert payload == report
    assert payload["clear"] == "each_normalization_live"
    assert payload["outcome"] == "blocked_on_host"
    assert payload["reason"] == "no_host_requested"
    assert payload["formal_done"] is False
    assert payload["pass_rate"] is None
    assert payload["claimed_43_of_43"] is False
    assert payload["matrix_reused_as_formal"] is False
    assert payload["historical_table_is_formal_proof"] is False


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
    before_normalization = NORMALIZATION.read_bytes()
    before_comparison = COMPARISON.read_bytes()
    before_results = RESULTS.read_bytes()
    build_report(
        before_normalization.decode("utf-8"),
        before_comparison.decode("utf-8"),
        before_results.decode("utf-8"),
        capture=_live(formal_done=True),
    )
    assert NORMALIZATION.read_bytes() == before_normalization
    assert COMPARISON.read_bytes() == before_comparison
    assert RESULTS.read_bytes() == before_results
