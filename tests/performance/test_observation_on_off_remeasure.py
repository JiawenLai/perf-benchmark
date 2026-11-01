"""W4-3: metrics-on Observation on/off remeasure, not an LR-2 or RS-9 redo."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from benchmarks.observation_dcp_overhead import CLEAR as RS9_CLEAR
from benchmarks.observation_live_overhead import CLEAR as LR2_CLEAR
from benchmarks.observation_on_off_remeasure import (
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
    WAVE,
    build_report,
    main,
    record_remeasure,
)


ROOT = Path(__file__).resolve().parents[2]
COMPARISON = (
    ROOT / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
LOCK = ROOT / "researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md"
NARRATIVE = ROOT / "docs/research/observation-on-off-remeasure-2026-11-01.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
LR2_LOCK = ROOT / "researchy/ac-lock-2026-10-30-lr2-obs-overhead.md"
LR2_MODULE = ROOT / "benchmarks/observation_live_overhead.py"
RS9_LOCK = ROOT / "researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md"
OBSERVATION = ROOT / "docs/observation.md"
OPEN_ROW = "Observation 深度与开销"


def _side(run_id, observation, server_collection, value, metrics="on"):
    return {
        "run_id": run_id,
        "observation": observation,
        "server_collection": server_collection,
        "value": value,
        "metrics": metrics,
    }


def _live(**overrides):
    capture = {
        "source": "live",
        "condition_id": "w4-cond-1",
        "engine": "sglang",
        "model": "Qwen3.5-4B",
        "workload_id": "random-16",
        "concurrency": 1,
        "metric": "e2e_s",
        "metrics_enabled": True,
        "image_id": "sha256:f832b5c39559abcdef",
        "base_url": LIVE_BASE_URL,
        "container": "perf-validation-sglang",
        "on": _side("run-w4-aaa111", "on", "on", "12.5"),
        "off": _side("run-w4-bbb222", "off", "off", "11"),
    }
    capture.update(overrides)
    return capture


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


def test_default_report_is_blocked_and_does_not_close_formal():
    report = build_report(COMPARISON.read_text(encoding="utf-8"))
    assert report["card"] == CARD == "W4-3"
    assert report["wave"] == WAVE == "W4-3"
    assert report["tip"] == TIP == "8d511c8c5304fcc7543f3a3420bcb76a463c0aa6"
    assert report["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert FORMAL_STAMP_TIP == "0f3df1030814ebb73d1fb91023fa666712b03531"
    assert report["tip_move"] == TIP_MOVE == "docs-only #111+#113"
    assert report["clear"] == CLEAR == "obs_on_off_remeasure"
    assert report["clear_means"] == CLEAR_MEANS
    assert "formal_done false" in CLEAR_MEANS
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert "Soft-OK blocked_on_host closes Formal" in CLEAR_DOES_NOT_MEAN
    assert report["outcome"] == "blocked_on_host"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["eng_allows_blocked_on_host_as_done"] is False
    assert report["overhead"] is None
    assert report["zero_overhead"] is False
    assert report["metrics_on"] is False
    assert report["lr2_redone"] is False
    assert report["rs9_soft_ok_redone"] is False
    assert report["lr2_clear"] == LR2_CLEAR == "obs_on_off_overhead"
    assert report["rs9_clear"] == RS9_CLEAR == "dcp_capability_and_overhead"
    assert report["live_observation_run"] is False
    assert report["image_verified"] is False
    assert report["dig_hold"] is True
    assert report["scope"] == "W4-3"
    assert report["gap_row_present"] is True
    assert report["live"] is None
    assert report["configured_image_prefix"] == IMAGE_PREFIX == "f832b5c39559"
    assert report["prior_image_prefix"] == PRIOR_IMAGE_PREFIX == "06e4f2ed21af"
    assert report["live_base_url"] == LIVE_BASE_URL
    check = report["required_host"]
    assert check["role"] == "required_not_measured"
    assert check["executed"] is False
    assert check["measured"] is False
    assert check["overhead"] is None
    assert check["formal_done"] is False
    assert report["service"]["reason"] == "no_host_requested"
    assert report["service"]["formal_done"] is False
    assert report["service"]["overhead"] is None
    assert report["service"]["new_run_id"] is None
    assert report["service"]["live_observation_run"] is False
    assert "W4-1" in report["excluded"]
    assert "W4-2" in report["excluded"]
    assert "W4-4" in report["excluded"]
    assert "#111" in report["excluded"]
    assert "#113" in report["excluded"]


def test_citations_name_w4_3_and_the_lr2_pointers():
    report = build_report("placeholder")
    citations = report["citations"]
    assert citations["tip"] == TIP
    assert citations["formal_stamp_tip"] == FORMAL_STAMP_TIP
    assert citations["notion"].endswith("40a91aaf20ca81e187d1e3569044bdbf")
    assert citations["lock"].endswith("ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md")
    assert citations["lr2_lock"].endswith("ac-lock-2026-10-30-lr2-obs-overhead.md")
    assert citations["lr2_harness"].endswith("observation_live_overhead.py")
    assert citations["lr2_narrative"].endswith("observation-live-overhead-2026-10-30.md")
    assert citations["rs9_lock"].endswith("ac-lock-2026-10-29-rs9-observation-dcp-overhead.md")
    assert citations["observation"] == "docs/observation.md"
    assert citations["open_observation_row"] == OPEN_ROW
    assert citations["live_host"] == LIVE_BASE_URL
    assert citations["configured_image_prefix"] == "f832b5c39559"
    assert citations["metrics_path"] == "/metrics"
    for path in (LOCK, NARRATIVE, MAP, LR2_LOCK, LR2_MODULE, RS9_LOCK, OBSERVATION, COMPARISON):
        assert path.is_file()
    assert report["gap_row_present"] is False
    assert report["overhead"] is None


def test_unreachable_host_is_soft_ok_and_not_formal_done():
    report = build_report(
        COMPARISON.read_text(encoding="utf-8"),
        base_url=LIVE_BASE_URL,
        transport=_Down(),
    )
    assert report["outcome"] == "blocked_on_host"
    assert report["service"]["reason"] == "host_unavailable"
    assert report["formal_done"] is False
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_formal"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["overhead"] is None
    assert report["metrics_on"] is False
    assert report["on_run_id"] is None
    assert report["off_run_id"] is None
    assert report["live_observation_run"] is False
    assert report["required_host"]["executed"] is False
    assert report["lr2_redone"] is False
    assert report["zero_overhead"] is False


def test_metrics_on_does_not_launch_a_run_or_invent_an_overhead():
    transport = _MetricsOn()
    report = build_report(
        COMPARISON.read_text(encoding="utf-8"),
        base_url=LIVE_BASE_URL,
        transport=transport,
    )
    assert transport.calls == ["models", "metrics"]
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["service"]["reason"] == "live_contrast_not_executed"
    assert report["service"]["metrics_http_status"] == 200
    assert report["metrics_on"] is True
    assert report["formal_done"] is False
    assert report["overhead"] is None
    assert report["zero_overhead"] is False
    assert report["live_observation_run"] is False
    assert report["service"]["live_observation_run"] is False
    assert report["service"]["new_run_id"] is None
    assert report["soft_ok_closes_formal"] is False
    assert report["required_host"]["executed"] is False


def test_metrics_off_and_model_mismatches_stay_unmeasured():
    text = COMPARISON.read_text(encoding="utf-8")
    empty = build_report(text, base_url=LIVE_BASE_URL, transport=_MetricsOn(nbytes=0))
    assert empty["outcome"] == "blocked_on_host"
    assert empty["service"]["reason"] == "metrics_off"
    assert empty["overhead"] is None
    assert empty["formal_done"] is False
    assert empty["metrics_on"] is False

    missing = build_report(text, base_url=LIVE_BASE_URL, transport=_MetricsOn(metrics_status=404))
    assert missing["service"]["reason"] == "metrics_off"
    assert missing["overhead"] is None

    owner_transport = _MetricsOn(owned_by="other")
    owner = build_report(text, base_url=LIVE_BASE_URL, transport=owner_transport)
    assert owner["service"]["reason"] == "owned_by_mismatch"
    assert owner_transport.calls == ["models"]
    assert owner["overhead"] is None
    assert owner["formal_done"] is False

    down = build_report(text, base_url=LIVE_BASE_URL, transport=_MetricsOn(model_status=503))
    assert down["service"]["reason"] == "service_down"
    assert down["overhead"] is None
    assert down["formal_done"] is False


def test_live_pair_records_the_delta_and_stays_not_formal():
    before = COMPARISON.read_bytes()
    report = build_report(COMPARISON.read_text(encoding="utf-8"), capture=_live())
    assert COMPARISON.read_bytes() == before
    assert report["outcome"] == "live_remeasure_recorded"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["soft_ok"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["overhead"] == "1.5"
    assert report["zero_overhead"] is False
    assert report["metrics_on"] is True
    assert report["on_run_id"] == "run-w4-aaa111"
    assert report["off_run_id"] == "run-w4-bbb222"
    assert report["live_observation_run"] is False
    assert report["image_verified"] is False
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["overhead"] is None
    assert report["lr2_redone"] is False
    assert report["rs9_soft_ok_redone"] is False
    assert report["history_rewritten"] is False
    live = report["live"]
    assert live["verdict"] == "live_remeasure_recorded"
    assert live["clear"] == "obs_on_off_remeasure"
    assert live["formal_done"] is False
    assert live["zero_overhead"] is False
    assert live["image_prefix_matches"] is True
    assert live["image_verified"] is False
    assert live["lr2_clear"] == "obs_on_off_overhead"


def test_a_measured_zero_delta_is_not_a_zero_overhead_claim():
    result = record_remeasure(
        _live(
            on=_side("run-w4-aaa111", "on", "on", "11"),
            off=_side("run-w4-bbb222", "off", "off", "11"),
        )
    )
    assert result["verdict"] == "live_remeasure_recorded"
    assert result["overhead"] == "0"
    assert result["zero_overhead"] is False
    assert result["formal_done"] is False


def test_formal_done_flag_is_refused():
    result = record_remeasure(_live(formal_done=True))
    assert result["verdict"] == "rejected"
    assert result["reason"] == "formal_done_refused"
    assert result["formal_done"] is False
    assert result["overhead"] is None
    assert result["measured"] is False


def test_prior_image_metrics_off_and_old_run_ids_are_refused():
    prior = record_remeasure(_live(image_id="sha256:06e4f2ed21afdead"))
    assert prior["reason"] == "prior_image_is_not_wave4"
    assert prior["overhead"] is None
    assert prior["formal_done"] is False

    both = record_remeasure(_live(image_id="f832b5c39559-and-06e4f2ed21af"))
    assert both["reason"] == "prior_image_is_not_wave4"

    missing = record_remeasure(_live(image_id="sha256:not-the-wave4-image"))
    assert missing["reason"] == "image_prefix_mismatch"
    assert missing["overhead"] is None

    blank = record_remeasure(_live(image_id=""))
    assert blank["reason"] == "image_id_required"

    off = record_remeasure(_live(metrics_enabled=False))
    assert off["reason"] == "metrics_off_is_not_remeasure"
    assert off["metrics_on"] is False

    side = record_remeasure(_live(off=_side("run-w4-bbb222", "off", "off", "11", metrics="off")))
    assert side["reason"] == "metrics_off_is_not_remeasure"

    old = record_remeasure(_live(on=_side("run-live-on", "on", "on", "12.5")))
    assert old["reason"] == "wave4_run_id_required"
    assert old["overhead"] is None

    published = record_remeasure(_live(on=_side("run-2809493ebe78", "on", "on", "12.5")))
    assert published["reason"] == "published_run_is_not_live"


def test_lr2_and_rs9_sources_do_not_close_the_remeasure():
    lr2 = record_remeasure(_live(source="lr2"))
    assert lr2["reason"] == "lr2_is_not_wave4_remeasure"
    assert lr2["clear"] == "obs_on_off_remeasure"
    assert lr2["lr2_redone"] is False
    assert lr2["overhead"] is None
    assert lr2["formal_done"] is False

    named = record_remeasure(_live(source="obs_on_off_overhead"))
    assert named["reason"] == "lr2_is_not_wave4_remeasure"

    rs9 = record_remeasure(_live(source="rs9_soft_ok"))
    assert rs9["reason"] == "rs9_soft_ok_is_not_wave4_remeasure"
    assert rs9["rs9_soft_ok_redone"] is False
    assert rs9["overhead"] is None

    estimate = record_remeasure(_live(source="estimate"))
    assert estimate["reason"] == "estimate_is_not_measured"
    assert estimate["overhead"] is None

    linked = record_remeasure(_live(source="link_up"))
    assert linked["reason"] == "link_up_is_not_overhead"


def test_zero_claim_alloy_stop_and_condition_mismatches_are_refused():
    claimed = record_remeasure(_live(zero_overhead=True))
    assert claimed["reason"] == "zero_overhead_claim"
    assert claimed["zero_overhead"] is False
    assert claimed["formal_done"] is False
    assert claimed["overhead"] is None

    words = record_remeasure(_live(conclusion="overhead is zero"))
    assert words["reason"] == "zero_overhead_claim"

    alloy = record_remeasure(_live(off=_side("run-w4-bbb222", "off", "on", "11")))
    assert alloy["reason"] == "alloy_stop_is_not_server_off"
    assert alloy["overhead"] is None

    same = record_remeasure(_live(off=_side("run-w4-aaa111", "off", "off", "11")))
    assert same["reason"] == "distinct_run_ids_required"

    host = record_remeasure(_live(base_url="http://127.0.0.1:30000"))
    assert host["reason"] == "host_mismatch"
    assert host["overhead"] is None

    model = record_remeasure(_live(model="other"))
    assert model["reason"] == "model_mismatch"

    container = record_remeasure(_live(container="other-container"))
    assert container["reason"] == "container_mismatch"

    declared = record_remeasure(_live(declared_overhead="0"))
    assert declared["reason"] == "declared_overhead_disagrees"
    assert declared["overhead"] is None


def test_trailing_slash_on_the_configured_host_is_the_same_host():
    result = record_remeasure(_live(base_url=LIVE_BASE_URL + "/"))
    assert result["verdict"] == "live_remeasure_recorded"
    assert result["formal_done"] is False
    assert result["base_url"] == LIVE_BASE_URL


def test_local_metrics_endpoint_is_probed_and_does_not_start_a_run():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/v1/models":
                payload = json.dumps(
                    {
                        "data": [{"id": "Qwen3.5-4B", "owned_by": "sglang"}],
                    }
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
        report = build_report("no row", base_url=base)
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
    assert report["overhead"] is None
    assert report["live_observation_run"] is False
    assert report["required_host"]["base_url"] == LIVE_BASE_URL
    assert report["required_host"]["executed"] is False


def test_configured_host_probe_does_not_claim_formal_or_an_overhead():
    report = build_report(COMPARISON.read_text(encoding="utf-8"), base_url=LIVE_BASE_URL)
    assert report["formal_done"] is False
    assert report["overhead"] is None
    assert report["zero_overhead"] is False
    assert report["live_observation_run"] is False
    assert report["soft_ok_closes_formal"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["required_host"]["executed"] is False
    assert report["service"]["new_run_id"] is None
    assert report["service"]["live_observation_run"] is False
    assert report["outcome"] in {"blocked_on_host", "live_contrast_not_executed"}
    if report["outcome"] == "blocked_on_host":
        assert report["soft_ok"] is True
        assert report["service"]["reason"] in {
            "host_unavailable",
            "service_down",
            "metrics_off",
            "metrics_unreachable",
            "model_mismatch",
            "owned_by_mismatch",
        }


def test_cli_no_probe_writes_blocked_on_host(tmp_path):
    output = tmp_path / "report.json"
    main(["--comparison", str(COMPARISON), "--no-probe", "--output", str(output)])
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["clear"] == "obs_on_off_remeasure"
    assert payload["outcome"] == "blocked_on_host"
    assert payload["formal_done"] is False
    assert payload["overhead"] is None
    assert payload["zero_overhead"] is False
    assert payload["live_observation_run"] is False
    assert payload["base_url"] is None


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert FORMAL_STAMP_TIP in document
        assert "obs_on_off_remeasure" in document
        assert CLEAR_MEANS in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert "40a91aaf20ca81e187d1e3569044bdbf" in document
        assert LIVE_BASE_URL in document
        assert "f832b5c39559" in document
        assert "blocked_on_host" in document
        assert "formal_done" in document
        assert OPEN_ROW in document
    assert "does not merge" in lock
    assert "dig HOLD" in lock
    assert "Eng HOLD" in lock
    assert "W4-3 only" in lock
    assert "10963" in lock
    assert "11000" in lock
    assert "## W4-3 — live Observation on/off remeasure with metrics on" in mapped
    assert "## LR-2 / W3-2 — live Observation on/off overhead" in mapped
    lr2 = LR2_MODULE.read_text(encoding="utf-8")
    assert 'CLEAR = "obs_on_off_overhead"' in lr2
    assert "obs_on_off_remeasure" not in lr2
    module = ROOT / "benchmarks/observation_on_off_remeasure.py"
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "perf_benchmark" not in module.parts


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


def test_published_history_file_is_not_rewritten():
    before = COMPARISON.read_bytes()
    build_report(before.decode("utf-8"), capture=_live(formal_done=True))
    assert COMPARISON.read_bytes() == before
