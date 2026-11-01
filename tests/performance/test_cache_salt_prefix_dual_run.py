"""W4-4: cache_salt + alternate prefix dual-run. Soft-OK is not Formal Done."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from benchmarks.cache_salt_prefix_dual_run import (
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    FORMAL_STAMP_TIP,
    IMAGE_PREFIX,
    LIVE_BASE_URL,
    PRIOR_IMAGE_PREFIX,
    TIP,
    TIP_MOVE,
    VLLM_IMAGE_PREFIX,
    VLLM_IMAGE_REPO,
    WAVE,
    build_report,
    main,
    observed_cached_token,
    record_dual_run,
)


ROOT = Path(__file__).resolve().parents[2]
SGLANG_HISTORY = (
    ROOT / "benchmarks/real_serving_validation_2026_10_28/cache_sglang_results.md"
)
VLLM_HISTORY = ROOT / "benchmarks/real_serving_validation_2026_10_28/cache_vllm_results.md"
LOCK = ROOT / "researchy/ac-lock-2026-11-01-w4-4-cache-salt-prefix.md"
NARRATIVE = ROOT / "docs/research/cache-salt-prefix-dual-run-2026-11-01.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
W4_3_LOCK = ROOT / "researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md"
W4_3_MODULE = ROOT / "benchmarks/observation_on_off_remeasure.py"


def _scheme(name, run_id, tokens=None, **extra):
    row = {"scheme": name, "run_id": run_id}
    if tokens is not None:
        row["cached_tokens"] = tokens
    row.update(extra)
    return row


def _engine(engine, image_id, schemes, **extra):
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
        "schemes": schemes,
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
            _engine(
                "sglang",
                "sha256:f832b5c39559abcdef",
                [
                    _scheme("cache_salt", "run-w4-sg-salt"),
                    _scheme("first_turn_prefix", "run-w4-sg-prefix"),
                ],
            ),
            _engine(
                "vllm",
                "sha256:wave4vllmdeadbeef",
                [
                    _scheme("cache_salt", "run-w4-vl-salt"),
                    _scheme("first_turn_prefix", "run-w4-vl-prefix"),
                ],
            ),
        ],
    }
    capture.update(overrides)
    return capture


def _texts():
    return SGLANG_HISTORY.read_text(encoding="utf-8"), VLLM_HISTORY.read_text(encoding="utf-8")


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
    sglang, vllm = _texts()
    report = build_report(sglang, vllm)
    assert report["card"] == CARD == "W4-4"
    assert report["wave"] == WAVE == "W4-4"
    assert report["tip"] == TIP == "3912814131a924c42dda7c6b31564db170ee9b02"
    assert report["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert FORMAL_STAMP_TIP == "0f3df1030814ebb73d1fb91023fa666712b03531"
    assert report["tip_move"] == TIP_MOVE == "after #118"
    assert report["formal_stamp"] == "Wave-4 OPEN"
    assert report["clear"] == CLEAR == "cache_salt_prefix_dual_run"
    assert report["clear_means"] == CLEAR_MEANS
    assert "formal_done false" in CLEAR_MEANS
    assert "SGLang then vLLM" in CLEAR_MEANS
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert "inventing cache hit rates" in CLEAR_DOES_NOT_MEAN
    assert "no_host_requested alone closes Formal" in CLEAR_DOES_NOT_MEAN
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "no_host_requested"
    assert report["soft_ok_label"] == "no_host_requested"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["no_host_requested_closes_formal"] is False
    assert report["eng_allows_blocked_on_host_as_done"] is False
    assert report["cache_hit_rate"] is None
    assert report["overhead"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["hit_rate_invented"] is False
    assert report["measured_hit_rate"] is False
    assert report["metrics_on"] is False
    assert report["dual_run_executed"] is False
    assert report["observation_started"] is False
    assert report["image_verified"] is False
    assert report["w4_3_redone"] is False
    assert report["lr2_redone"] is False
    assert report["codex_116_redone"] is False
    assert report["rs9_soft_ok_redone"] is False
    assert report["dig_hold"] is True
    assert report["scope"] == "W4-4"
    assert report["history_present"] is True
    assert report["history_rewritten"] is False
    assert report["live"] is None
    assert report["run_ids"] is None
    assert report["cached_tokens"] is None
    assert report["configured_sglang_image_prefix"] == IMAGE_PREFIX == "f832b5c39559"
    assert report["configured_vllm_image_prefix"] is VLLM_IMAGE_PREFIX is None
    assert report["configured_vllm_image_repo"] == VLLM_IMAGE_REPO
    assert report["prior_image_prefix"] == PRIOR_IMAGE_PREFIX == "06e4f2ed21af"
    assert report["engine_order"] == ["sglang", "vllm"]
    assert report["live_base_url"] == LIVE_BASE_URL
    check = report["required_host"]
    assert check["role"] == "required_not_measured"
    assert check["executed"] is False
    assert check["measured"] is False
    assert check["formal_done"] is False
    assert check["cache_hit_rate"] is None
    assert check["overhead"] is None
    assert check["order"] == ["sglang", "vllm"]
    assert check["vllm"]["image_prefix"] is None
    assert report["service"]["reason"] == "no_host_requested"
    assert report["service"]["formal_done"] is False
    assert report["service"]["cache_hit_rate"] is None
    assert report["service"]["overhead"] is None
    assert report["service"]["run_ids"] is None
    assert report["service"]["dual_run_executed"] is False
    assert report["service"]["observation_started"] is False
    assert report["service"]["vllm_phase"] == "not_executed"
    for item in ("W4-1", "W4-2", "W4-3 redo", "dig", "homepage", "#116", "LR-2", "RS-9"):
        assert item in report["excluded"]


def test_citations_name_w4_4_and_leave_w4_3_in_place():
    report = build_report("no salt", "no salt")
    citations = report["citations"]
    assert citations["tip"] == TIP
    assert citations["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert citations["notion"].endswith("40a91aaf20ca81ba9341d54fc60e3934")
    assert citations["lock"].endswith("ac-lock-2026-11-01-w4-4-cache-salt-prefix.md")
    assert citations["w4_3_lock"].endswith("ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md")
    assert citations["w4_3_harness"].endswith("observation_on_off_remeasure.py")
    assert citations["sglang_history"].endswith("cache_sglang_results.md")
    assert citations["vllm_history"].endswith("cache_vllm_results.md")
    assert citations["vllm_image_prefix"] is None
    assert citations["sglang_image_prefix"] == "f832b5c39559"
    assert citations["metrics_path"] == "/metrics"
    for path in (LOCK, NARRATIVE, MAP, W4_3_LOCK, W4_3_MODULE, SGLANG_HISTORY, VLLM_HISTORY):
        assert path.is_file()
    assert report["history_present"] is False
    assert report["cache_hit_rate"] is None
    assert report["overhead"] is None
    module = ROOT / "benchmarks/cache_salt_prefix_dual_run.py"
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "perf_benchmark" not in module.parts


def test_unreachable_host_is_distinct_from_no_host_requested():
    sglang, vllm = _texts()
    report = build_report(sglang, vllm, base_url=LIVE_BASE_URL, transport=_Down())
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "host_unavailable"
    assert report["reason"] != "no_host_requested"
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["formal_done"] is False
    assert report["cache_hit_rate"] is None
    assert report["overhead"] is None
    assert report["null_metrics_as_zero"] is False
    assert report["zero_claim"] is False
    assert report["run_ids"] is None
    assert report["metrics_on"] is False
    assert report["dual_run_executed"] is False
    assert report["observation_started"] is False
    assert report["required_host"]["executed"] is False
    assert report["service"]["vllm_phase"] == "not_executed"


def test_metrics_on_does_not_launch_a_dual_run_or_invent_a_hit_rate():
    transport = _MetricsOn()
    sglang, vllm = _texts()
    report = build_report(sglang, vllm, base_url=LIVE_BASE_URL, transport=transport)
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
    assert report["cache_hit_rate"] is None
    assert report["overhead"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["run_ids"] is None
    assert report["cached_tokens"] is None
    assert report["dual_run_executed"] is False
    assert report["observation_started"] is False
    assert report["service"]["observation_started"] is False
    assert report["required_host"]["executed"] is False


def test_metrics_off_and_model_mismatches_stay_unmeasured():
    sglang, vllm = _texts()
    empty = build_report(sglang, vllm, base_url=LIVE_BASE_URL, transport=_MetricsOn(nbytes=0))
    assert empty["outcome"] == "blocked_on_host"
    assert empty["reason"] == "metrics_off"
    assert empty["cache_hit_rate"] is None
    assert empty["overhead"] is None
    assert empty["formal_done"] is False

    missing = build_report(
        sglang, vllm, base_url=LIVE_BASE_URL, transport=_MetricsOn(metrics_status=404)
    )
    assert missing["reason"] == "metrics_off"
    assert missing["cache_hit_rate"] is None

    owner_transport = _MetricsOn(owned_by="vllm")
    owner = build_report(sglang, vllm, base_url=LIVE_BASE_URL, transport=owner_transport)
    assert owner["reason"] == "owned_by_mismatch"
    assert owner_transport.calls == ["models"]
    assert owner["formal_done"] is False
    assert owner["cache_hit_rate"] is None
    assert owner["dual_run_executed"] is False

    down = build_report(sglang, vllm, base_url=LIVE_BASE_URL, transport=_MetricsOn(model_status=503))
    assert down["reason"] == "service_down"
    assert down["formal_done"] is False
    assert down["overhead"] is None


def test_live_capture_records_run_ids_and_stays_not_formal():
    before_sglang = SGLANG_HISTORY.read_bytes()
    before_vllm = VLLM_HISTORY.read_bytes()
    sglang, vllm = _texts()
    report = build_report(sglang, vllm, capture=_live())
    assert SGLANG_HISTORY.read_bytes() == before_sglang
    assert VLLM_HISTORY.read_bytes() == before_vllm
    assert report["outcome"] == "live_remeasure_recorded"
    assert report["reason"] == "live_capture"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["soft_ok"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["cache_hit_rate"] is None
    assert report["overhead"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["measured_hit_rate"] is False
    assert report["dual_run_executed"] is False
    assert report["observation_started"] is False
    assert report["image_verified"] is False
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["cache_hit_rate"] is None
    assert report["w4_3_redone"] is False
    assert report["codex_116_redone"] is False
    assert report["history_rewritten"] is False
    assert report["run_ids"]["sglang"]["cache_salt"] == "run-w4-sg-salt"
    assert report["run_ids"]["vllm"]["first_turn_prefix"] == "run-w4-vl-prefix"
    assert report["cached_tokens"]["sglang"]["cache_salt"] is None
    assert report["cached_tokens"]["vllm"]["first_turn_prefix"] is None
    live = report["live"]
    assert live["verdict"] == "live_remeasure_recorded"
    assert live["clear"] == "cache_salt_prefix_dual_run"
    assert live["formal_done"] is False
    assert live["cache_hit_rate"] is None
    assert live["alternate_scheme"] == "first_turn_prefix"
    assert live["engines"] == ["sglang", "vllm"]
    assert live["unobserved_cached_token"] is True
    assert live["explicit_zero_observed"] is False
    assert live["image_verified"] is False
    assert live["dual_run_executed"] is False


def test_explicit_zero_tokens_are_not_a_zero_hit_rate_claim():
    capture = _live()
    capture["engines"][0]["schemes"][0] = _scheme("cache_salt", "run-w4-sg-salt", [0, 0, 0, 0])
    result = record_dual_run(capture)
    assert result["verdict"] == "live_remeasure_recorded"
    assert result["cached_tokens"]["sglang"]["cache_salt"] == [0, 0, 0, 0]
    assert result["cached_tokens"]["sglang"]["first_turn_prefix"] is None
    assert result["cache_hit_rate"] is None
    assert result["overhead"] is None
    assert result["zero_claim"] is False
    assert result["null_metrics_as_zero"] is False
    assert result["explicit_zero_observed"] is True
    assert result["formal_done"] is False
    assert result["measured_hit_rate"] is False


def test_question_mark_stays_unobserved_and_junk_is_not_coerced_to_zero():
    assert observed_cached_token(0) == 0
    assert observed_cached_token(None) is None
    assert observed_cached_token("?") is None
    assert observed_cached_token("") is None
    assert observed_cached_token(False) is None
    assert observed_cached_token(0.0) is None
    capture = _live()
    capture["engines"][1]["schemes"][1] = _scheme(
        "first_turn_prefix", "run-w4-vl-prefix", ["?", None, 16]
    )
    marked = record_dual_run(capture)
    assert marked["verdict"] == "live_remeasure_recorded"
    assert marked["cached_tokens"]["vllm"]["first_turn_prefix"] == [None, None, 16]
    assert 0 not in marked["cached_tokens"]["vllm"]["first_turn_prefix"]
    assert marked["cache_hit_rate"] is None
    assert marked["null_metrics_as_zero"] is False
    assert marked["unobserved_cached_token"] is True

    capture["engines"][1]["schemes"][1] = _scheme(
        "first_turn_prefix", "run-w4-vl-prefix", [0.0]
    )
    junk = record_dual_run(capture)
    assert junk["reason"] == "cached_token_not_integer"
    assert junk["cache_hit_rate"] is None
    assert junk["cached_tokens"] is None
    assert junk["formal_done"] is False


def test_formal_done_hit_rate_and_zero_overhead_are_refused():
    done = record_dual_run(_live(formal_done=True))
    assert done["reason"] == "formal_done_refused"
    assert done["formal_done"] is False
    assert done["cache_hit_rate"] is None
    assert done["run_ids"] is None

    accepted = record_dual_run(_live(acceptance="accepted"))
    assert accepted["reason"] == "formal_done_refused"
    assert accepted["acceptance"] == "not_yet_accepted"

    rate = record_dual_run(_live(cache_hit_rate=0))
    assert rate["reason"] == "invented_cache_hit_rate"
    assert rate["cache_hit_rate"] is None
    assert rate["hit_rate_invented"] is False
    assert rate["formal_done"] is False

    overhead = record_dual_run(_live(overhead=0))
    assert overhead["reason"] == "null_overhead_is_not_zero"
    assert overhead["overhead"] is None
    assert overhead["zero_claim"] is False

    other = record_dual_run(_live(overhead=1.5))
    assert other["reason"] == "overhead_is_not_this_card"
    assert other["overhead"] is None

    claimed = record_dual_run(_live(zero_cache_hit=True))
    assert claimed["reason"] == "zero_claim_refused"
    assert claimed["zero_claim"] is False

    words = record_dual_run(_live(conclusion="cache hit rate is zero"))
    assert words["reason"] == "zero_claim_refused"
    assert words["cache_hit_rate"] is None


def test_published_images_and_run_ids_are_not_this_dual_run():
    prior = record_dual_run(
        _live(
            engines=[
                _engine(
                    "sglang",
                    "sha256:06e4f2ed21afdead",
                    [
                        _scheme("cache_salt", "run-w4-sg-salt"),
                        _scheme("first_turn_prefix", "run-w4-sg-prefix"),
                    ],
                ),
                _live()["engines"][1],
            ]
        )
    )
    assert prior["reason"] == "prior_image_is_not_wave4"
    assert prior["formal_done"] is False
    assert prior["cache_hit_rate"] is None

    published = record_dual_run(
        _live(
            engines=[
                _live()["engines"][0],
                _engine(
                    "vllm",
                    "sha256:b5416a515191bdbd",
                    [
                        _scheme("cache_salt", "run-w4-vl-salt"),
                        _scheme("first_turn_prefix", "run-w4-vl-prefix"),
                    ],
                ),
            ]
        )
    )
    assert published["reason"] == "published_image_is_not_wave4"

    sglang_history = record_dual_run(
        _live(
            engines=[
                _engine(
                    "sglang",
                    "sha256:9c0bebd40abeffff",
                    [
                        _scheme("cache_salt", "run-w4-sg-salt"),
                        _scheme("first_turn_prefix", "run-w4-sg-prefix"),
                    ],
                ),
                _live()["engines"][1],
            ]
        )
    )
    assert sglang_history["reason"] == "published_image_is_not_wave4"

    missing = record_dual_run(
        _live(
            engines=[
                _engine(
                    "sglang",
                    "sha256:not-the-wave4-image",
                    [
                        _scheme("cache_salt", "run-w4-sg-salt"),
                        _scheme("first_turn_prefix", "run-w4-sg-prefix"),
                    ],
                ),
                _live()["engines"][1],
            ]
        )
    )
    assert missing["reason"] == "image_prefix_mismatch"

    borrowed = record_dual_run(
        _live(
            engines=[
                _live()["engines"][0],
                _engine(
                    "vllm",
                    "sha256:f832b5c39559aaaa",
                    [
                        _scheme("cache_salt", "run-w4-vl-salt"),
                        _scheme("first_turn_prefix", "run-w4-vl-prefix"),
                    ],
                ),
            ]
        )
    )
    assert borrowed["reason"] == "image_engine_mismatch"

    old = record_dual_run(
        _live(
            engines=[
                _engine(
                    "sglang",
                    "sha256:f832b5c39559abcdef",
                    [
                        _scheme("cache_salt", "run-old-salt"),
                        _scheme("first_turn_prefix", "run-w4-sg-prefix"),
                    ],
                ),
                _live()["engines"][1],
            ]
        )
    )
    assert old["reason"] == "wave4_run_id_required"
    assert old["run_ids"] is None

    published_run = record_dual_run(
        _live(
            engines=[
                _live()["engines"][0],
                _engine(
                    "vllm",
                    "sha256:wave4vllmdeadbeef",
                    [
                        _scheme("cache_salt", "run-e81c8ee56e82"),
                        _scheme("first_turn_prefix", "run-w4-vl-prefix"),
                    ],
                ),
            ]
        )
    )
    assert published_run["reason"] == "published_run_is_not_live"
    assert published_run["cache_hit_rate"] is None


def test_salt_alias_and_documented_other_are_one_alternate_not_a_third_result():
    aliased = _live()
    aliased["engines"][0]["schemes"][0]["scheme"] = "salt"
    aliased["engines"][1]["schemes"][0]["scheme"] = "salt"
    recorded = record_dual_run(aliased)
    assert recorded["verdict"] == "live_remeasure_recorded"
    assert recorded["run_ids"]["sglang"]["cache_salt"] == "run-w4-sg-salt"
    assert recorded["cache_hit_rate"] is None

    other = _live()
    for engine, salt_id, other_id in (
        (other["engines"][0], "run-w4-sg-salt", "run-w4-sg-other"),
        (other["engines"][1], "run-w4-vl-salt", "run-w4-vl-other"),
    ):
        engine["schemes"] = [
            _scheme("cache_salt", salt_id),
            _scheme("other", other_id, documented_as="session-scoped marker"),
        ]
    recorded_other = record_dual_run(other)
    assert recorded_other["verdict"] == "live_remeasure_recorded"
    assert recorded_other["alternate_scheme"] == "other"
    assert recorded_other["documented_as"] == "session-scoped marker"
    assert recorded_other["formal_done"] is False
    assert "first_turn_prefix" not in recorded_other["run_ids"]["sglang"]

    blank = _live()
    blank["engines"][0]["schemes"][1] = _scheme("other", "run-w4-sg-other")
    blank["engines"][1]["schemes"][1] = _scheme("other", "run-w4-vl-other")
    assert record_dual_run(blank)["reason"] == "other_scheme_not_documented"

    mixed = _live()
    mixed["engines"][1]["schemes"][1] = _scheme(
        "other", "run-w4-vl-other", documented_as="session-scoped marker"
    )
    assert record_dual_run(mixed)["reason"] == "scheme_mismatch"


def test_partial_order_and_baseline_do_not_become_the_dual_run():
    reversed_engines = _live(engines=list(reversed(_live()["engines"])))
    assert record_dual_run(reversed_engines)["reason"] == "sglang_then_vllm_required"

    salt_only = _live()
    salt_only["engines"][0]["schemes"] = [_scheme("cache_salt", "run-w4-sg-salt")]
    assert record_dual_run(salt_only)["reason"] == "alternate_scheme_required"

    prefix_only = _live()
    prefix_only["engines"][0]["schemes"] = [_scheme("first_turn_prefix", "run-w4-sg-prefix")]
    assert record_dual_run(prefix_only)["reason"] == "cache_salt_required"

    baseline = _live()
    baseline["engines"][0]["schemes"].append(_scheme("none", "run-w4-sg-none"))
    assert record_dual_run(baseline)["reason"] == "baseline_is_not_the_dual_run"

    same = _live()
    same["engines"][1]["schemes"][1] = _scheme("first_turn_prefix", "run-w4-sg-salt")
    assert record_dual_run(same)["reason"] == "distinct_run_ids_required"

    host = record_dual_run(_live(base_url="http://127.0.0.1:30000"))
    assert host["reason"] == "host_mismatch"
    assert host["cache_hit_rate"] is None

    metrics = _live()
    metrics["engines"][1]["metrics"] = "off"
    assert record_dual_run(metrics)["reason"] == "metrics_off_is_not_dual_run"


def test_history_observation_and_codex_116_sources_do_not_close_w4_4():
    published = record_dual_run(_live(source="cache_sglang_results"))
    assert published["reason"] == "published_cache_is_not_wave4"
    assert published["history_rewritten"] is False
    assert published["cache_hit_rate"] is None
    assert published["formal_done"] is False

    dated = record_dual_run(_live(source="2026-10-28"))
    assert dated["reason"] == "published_cache_is_not_wave4"

    redo = record_dual_run(_live(source="obs_on_off_remeasure"))
    assert redo["reason"] == "observation_remeasure_is_not_cache_dual_run"
    assert redo["w4_3_redone"] is False
    assert redo["clear"] == "cache_salt_prefix_dual_run"

    codex = record_dual_run(_live(source="#116"))
    assert codex["reason"] == "codex_116_is_not_w4_4"
    assert codex["codex_116_redone"] is False
    assert codex["lr2_redone"] is False

    rs9 = record_dual_run(_live(source="rs9_soft_ok"))
    assert rs9["reason"] == "rs9_soft_ok_is_not_w4_4"
    assert rs9["rs9_soft_ok_redone"] is False

    estimate = record_dual_run(_live(source="estimate"))
    assert estimate["reason"] == "estimate_is_not_measured"
    assert estimate["cache_hit_rate"] is None
    assert estimate["overhead"] is None


def test_trailing_slash_on_the_configured_host_is_the_same_host():
    result = record_dual_run(_live(base_url=LIVE_BASE_URL + "/"))
    assert result["verdict"] == "live_remeasure_recorded"
    assert result["formal_done"] is False
    assert result["base_url"] == LIVE_BASE_URL
    assert result["cache_hit_rate"] is None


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
        report = build_report("no salt", "no salt", base_url=base)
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
    assert report["cache_hit_rate"] is None
    assert report["overhead"] is None
    assert report["dual_run_executed"] is False
    assert report["observation_started"] is False
    assert report["required_host"]["base_url"] == LIVE_BASE_URL
    assert report["required_host"]["executed"] is False
    assert report["service"]["vllm_phase"] == "not_executed"


def test_configured_host_probe_does_not_claim_formal_or_a_hit_rate():
    sglang, vllm = _texts()
    report = build_report(sglang, vllm, base_url=LIVE_BASE_URL)
    assert report["formal_done"] is False
    assert report["cache_hit_rate"] is None
    assert report["overhead"] is None
    assert report["zero_claim"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["dual_run_executed"] is False
    assert report["observation_started"] is False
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


def test_cli_no_probe_writes_no_host_requested(tmp_path):
    output = tmp_path / "report.json"
    main(
        [
            "--sglang-history",
            str(SGLANG_HISTORY),
            "--vllm-history",
            str(VLLM_HISTORY),
            "--no-probe",
            "--output",
            str(output),
        ]
    )
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["clear"] == "cache_salt_prefix_dual_run"
    assert payload["outcome"] == "blocked_on_host"
    assert payload["reason"] == "no_host_requested"
    assert payload["formal_done"] is False
    assert payload["cache_hit_rate"] is None
    assert payload["overhead"] is None
    assert payload["zero_claim"] is False
    assert payload["dual_run_executed"] is False
    assert payload["base_url"] is None


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert FORMAL_STAMP_TIP in document
        assert "cache_salt_prefix_dual_run" in document
        assert CLEAR_MEANS in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert "40a91aaf20ca81ba9341d54fc60e3934" in document
        assert LIVE_BASE_URL in document
        assert "f832b5c39559" in document
        assert "docker.xuanyuan.run/vllm/vllm-openai:latest" in document
        assert "no_host_requested" in document
        assert "host_unavailable" in document
        assert "live_contrast_not_executed" in document
        assert "formal_done" in document
    assert "does not merge" in lock
    assert "dig HOLD" in lock
    assert "Eng HOLD" in lock
    assert "W4-4 only" in lock
    assert "10963" in lock
    assert "11000" in lock
    assert "盖章：全开" in lock
    assert "## W4-4 — cache_salt and alternate prefix on SGLang, then vLLM" in mapped
    assert "## W4-3 — live Observation on/off remeasure with metrics on" in mapped
    w4_3 = W4_3_MODULE.read_text(encoding="utf-8")
    assert 'CLEAR = "obs_on_off_remeasure"' in w4_3
    assert "cache_salt_prefix_dual_run" not in w4_3
    assert "cache_salt_prefix_dual_run" not in W4_3_LOCK.read_text(encoding="utf-8")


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
    before_sglang = SGLANG_HISTORY.read_bytes()
    before_vllm = VLLM_HISTORY.read_bytes()
    build_report(before_sglang.decode("utf-8"), before_vllm.decode("utf-8"), capture=_live(formal_done=True))
    assert SGLANG_HISTORY.read_bytes() == before_sglang
    assert VLLM_HISTORY.read_bytes() == before_vllm
