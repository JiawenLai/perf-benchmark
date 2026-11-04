"""Codex #116 residual: unconfigured is not probed-blocked, and null is not zero."""

import json
from pathlib import Path

from benchmarks.observation_dcp_overhead import CLEAR as RS9_CLEAR
from benchmarks.observation_host_evidence import (
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    LIVE_BASE_URL,
    LOCK_SHA256,
    NOTION,
    SGLANG_IMAGE,
    STAMP_BASE,
    STAMP_SHORT,
    TIP,
    TIP_SHORT,
    VLLM_IMAGE,
    W43_CLEAR,
    build_report,
    main,
)
from benchmarks.observation_live_overhead import CLEAR as LR2_CLEAR
from benchmarks.observation_on_off_remeasure import CLEAR as W43_MODULE_CLEAR


ROOT = Path(__file__).resolve().parents[2]
COMPARISON = (
    ROOT / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
NARRATIVE = ROOT / "docs/research/observation-host-evidence-2026-11-04.md"
ROW = "Observation 深度与开销"
HISTORICAL = "两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持"
CLOCK = "2026-11-04T03:00:00+00:00"
TARGET = LIVE_BASE_URL + "/v1/models"


def _side(run_id, observation, server, value):
    return {
        "run_id": run_id,
        "observation": observation,
        "server_collection": server,
        "value": value,
    }


def _live(**overrides):
    capture = {
        "source": "live",
        "host": "windows_docker",
        "image": SGLANG_IMAGE,
        "condition_id": "cx116-cond-1",
        "engine": "sglang",
        "model": "Qwen3.5-4B",
        "workload_id": "random-16",
        "concurrency": 1,
        "metric": "e2e_s",
        "on": _side("run-cx116-on", "on", "on", "12.5"),
        "off": _side("run-cx116-off", "off", "off", "11"),
    }
    capture.update(overrides)
    return capture


class _Down:
    def open(self, url):
        self.url = url
        raise TimeoutError("timed out")


class _Status:
    def __init__(self, status):
        self.status = status

    def open(self, _url):
        return {"status": self.status, "error": None}


def _text():
    return COMPARISON.read_text(encoding="utf-8")


def _honesty(report):
    assert report["clear"] == CLEAR == "obs_host_evidence_honest"
    assert report["formal_done"] is False
    assert report["formal_soft_ok"] is False
    assert report["acceptance"] == "not_yet_accepted"
    assert report["soft_ok_closes_formal"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["eng_accepts_soft_ok_formal"] is False
    assert report["no_host_requested_is_host_unavailable"] is False
    assert report["no_host_requested_is_formal_soft_ok"] is False
    assert report["overhead_null_is_zero"] is False
    assert report["overhead_null_is_pass"] is False
    assert report["overhead_null_is_monitoring_pass"] is False
    assert report["zero_overhead"] is False
    assert report["monitoring_overhead_pass"] is False
    assert report["live_observation_run"] is False
    assert report["lr2_reused_as_formal"] is False
    assert report["w4_3_redone"] is False
    assert report["rs9_soft_ok_redone"] is False
    assert report["history_rewritten"] is False
    assert report["squash_hold"] is True
    assert report["dig_hold"] is True


def test_unconfigured_is_not_host_unavailable_and_null_is_not_zero():
    transport = _Down()
    report = build_report("placeholder", transport=transport, clock=lambda: CLOCK)
    _honesty(report)
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "no_host_requested"
    assert report["host_evidence"] == "unconfigured"
    assert report["host_unavailable"] is None
    assert report["overhead"] is None
    assert report["overhead_unit"] is None
    assert report["overhead_with_unit"] is None
    assert report["new_run_id"] is None
    assert report["service"]["probed"] is False
    assert report["service"]["probed_at"] is None
    assert report["service"]["target"] is None
    assert report["service"]["probe_result"] is None
    assert report["service"]["host_unavailable"] is False
    assert report["service"]["formal_soft_ok"] is False
    assert not hasattr(transport, "url")


def test_probed_block_cites_time_target_and_result():
    transport = _Down()
    report = build_report(
        _text(),
        base_url=LIVE_BASE_URL + "/",
        transport=transport,
        clock=lambda: CLOCK,
    )
    _honesty(report)
    assert report["gap_row_present"] is True
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "host_unavailable"
    assert report["host_evidence"] == "probed_host_unavailable"
    assert report["soft_ok"] is True
    assert report["soft_ok_label"] == "blocked_on_host"
    assert report["overhead"] is None
    assert report["host_unavailable"] == {
        "probed_at": CLOCK,
        "target": TARGET,
        "probe_result": "TimeoutError: timed out",
    }
    assert transport.url == TARGET
    assert report["service"]["new_run_id"] is None
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["images"] == [SGLANG_IMAGE, VLLM_IMAGE]


def test_http_errors_stay_service_down_and_an_open_port_starts_no_run():
    down = build_report(_text(), base_url=LIVE_BASE_URL, transport=_Status(503), clock=lambda: CLOCK)
    _honesty(down)
    assert down["reason"] == "service_down"
    assert down["host_unavailable"] is None
    assert down["service"]["probed"] is True
    assert down["service"]["probe_result"] == "http_503"
    assert down["service"]["target"] == TARGET
    assert down["overhead"] is None

    up = build_report(_text(), base_url=LIVE_BASE_URL, transport=_Status(200), clock=lambda: CLOCK)
    _honesty(up)
    assert up["outcome"] == "live_contrast_not_executed"
    assert up["reason"] == "live_contrast_not_executed"
    assert up["soft_ok_label"] is None
    assert up["host_unavailable"] is None
    assert up["service"]["probe_result"] == "http_200"
    assert up["overhead"] is None
    assert up["new_run_id"] is None
    assert up["service"]["live_observation_run"] is False


def test_host_unavailable_without_probe_provenance_is_refused():
    missing = build_report(_text(), capture={"source": "host_unavailable"})
    _honesty(missing)
    assert missing["outcome"] == "rejected"
    assert missing["reason"] == "host_unavailable_requires_probe"
    assert missing["host_unavailable"] is None
    assert missing["overhead"] is None
    assert missing["soft_ok"] is False

    bare = build_report(
        _text(),
        capture={
            "reason": "host_unavailable",
            "probed_at": CLOCK,
            "target": "not-a-url",
            "probe_result": "down",
        },
    )
    assert bare["reason"] == "host_unavailable_requires_probe"
    assert bare["host_unavailable"] is None

    supplied = build_report(
        _text(),
        capture={
            "source": "host_unavailable",
            "probed_at": CLOCK,
            "target": TARGET,
            "probe_result": "URLError: timed out",
        },
    )
    _honesty(supplied)
    assert supplied["reason"] == "host_unavailable"
    assert supplied["host_unavailable"]["target"] == TARGET
    assert supplied["host_unavailable"]["probe_result"] == "URLError: timed out"
    assert supplied["overhead"] is None
    assert supplied["formal_done"] is False
    assert supplied["new_run_id"] is None


def test_no_host_requested_is_not_unavailable_or_formal_proof():
    mixed = build_report(
        _text(),
        capture={"source": "live", "reason": "no_host_requested", "host_unavailable": True},
    )
    assert mixed["reason"] == "no_host_requested_is_not_host_unavailable"
    assert mixed["host_unavailable"] is None
    assert mixed["no_host_requested_is_host_unavailable"] is False
    assert mixed["overhead"] is None
    assert mixed["formal_done"] is False

    prior = build_report(_text(), capture={"source": "no_host_requested"})
    assert prior["reason"] == "no_host_requested_is_not_formal_proof"
    assert prior["formal_soft_ok"] is False

    blocked = build_report(_text(), capture={"source": "blocked_on_host"})
    assert blocked["reason"] == "blocked_on_host_alone_is_not_formal_proof"
    assert blocked["lr2_reused_as_formal"] is False

    for source, reason in (
        ("lr2", "lr2_soft_ok_is_not_this_formal"),
        ("#116", "lr2_soft_ok_is_not_this_formal"),
        ("pr116", "lr2_soft_ok_is_not_this_formal"),
        ("obs_on_off_overhead", "lr2_soft_ok_is_not_this_formal"),
        ("rs9", "rs9_soft_ok_is_not_this_card"),
        ("rs9_soft_ok", "rs9_soft_ok_is_not_this_card"),
        ("#107", "rs9_soft_ok_is_not_this_card"),
        ("w4-3", "w4_3_is_not_this_card"),
        ("obs_on_off_remeasure", "w4_3_is_not_this_card"),
    ):
        report = build_report(_text(), capture={"source": source})
        assert report["reason"] == reason
        assert report["formal_done"] is False
        assert report["overhead"] is None
        assert report["w4_3_redone"] is False
        assert report["rs9_soft_ok_redone"] is False
        assert report["lr2_reused_as_formal"] is False


def test_null_overhead_is_not_zero_or_a_monitoring_pass():
    claimed = build_report(_text(), capture={"overhead": None, "zero_overhead": True})
    assert claimed["reason"] == "null_overhead_is_not_zero"
    assert claimed["overhead"] is None
    assert claimed["zero_overhead"] is False
    assert claimed["overhead_null_is_zero"] is False
    assert claimed["formal_done"] is False

    passed = build_report(_text(), capture={"monitoring_overhead_pass": True})
    assert passed["reason"] == "null_overhead_is_not_zero"
    assert passed["monitoring_overhead_pass"] is False
    assert passed["overhead_null_is_monitoring_pass"] is False

    words = build_report(_text(), capture=_live(conclusion="overhead is zero"))
    assert words["reason"] == "null_overhead_is_not_zero"
    assert words["overhead"] is None


def test_live_pair_records_a_number_with_units_and_does_not_close_formal():
    before = COMPARISON.read_bytes()
    report = build_report(
        _text(),
        base_url=LIVE_BASE_URL,
        capture=_live(),
        transport=_Down(),
        clock=lambda: CLOCK,
    )
    assert COMPARISON.read_bytes() == before
    _honesty(report)
    assert report["outcome"] == "live_overhead_recorded"
    assert report["host_evidence"] == "measured_overhead"
    assert report["overhead"] == "1.5"
    assert report["overhead_unit"] == "s"
    assert report["overhead_with_unit"] == "1.5 s"
    assert report["on_run_id"] == "run-cx116-on"
    assert report["off_run_id"] == "run-cx116-off"
    assert report["soft_ok"] is False
    assert report["formal_done"] is False
    assert report["zero_overhead"] is False
    assert report["monitoring_overhead_pass"] is False
    assert report["host_unavailable"] is None
    assert report["service"]["reason"] == "host_unavailable"
    assert report["image_verified"] is False
    assert report["required_host"]["executed"] is False

    vllm = build_report(_text(), capture=_live(image=VLLM_IMAGE))
    assert vllm["overhead_with_unit"] == "1.5 s"
    assert vllm["formal_done"] is False

    named = build_report(
        _text(),
        capture=_live(
            eng_named=True,
            on=_side("run-eng-on", "on", "on", "12.5"),
            off=_side("run-eng-off", "off", "off", "11"),
        ),
    )
    assert named["overhead"] == "1.5"
    assert named["formal_done"] is False


def test_a_measured_zero_delta_is_not_a_pass():
    report = build_report(
        _text(),
        capture=_live(
            on=_side("run-cx116-on", "on", "on", "11"),
            off=_side("run-cx116-off", "off", "off", "11"),
        ),
    )
    assert report["outcome"] == "live_overhead_recorded"
    assert report["overhead"] == "0"
    assert report["overhead_unit"] == "s"
    assert report["zero_overhead"] is False
    assert report["monitoring_overhead_pass"] is False
    assert report["formal_done"] is False
    assert report["overhead_null_is_zero"] is False


def test_old_run_ids_images_and_close_flags_are_refused():
    published = build_report(
        _text(),
        capture=_live(on=_side("run-2809493ebe78", "on", "on", "12.5")),
    )
    assert published["reason"] == "published_run_is_not_this_formal"
    assert published["overhead"] is None

    wave4 = build_report(
        _text(),
        capture=_live(on=_side("run-w4-aaa", "on", "on", "12.5")),
    )
    assert wave4["reason"] == "w4_3_run_is_not_this_card"
    assert wave4["w4_3_redone"] is False

    plain = build_report(
        _text(),
        capture=_live(on=_side("run-live-on", "on", "on", "12.5")),
    )
    assert plain["reason"] == "cx116_run_id_required"

    image = build_report(_text(), capture=_live(image="other:latest"))
    assert image["reason"] == "image_not_xuanyuan"
    assert image["overhead"] is None

    host = build_report(_text(), capture=_live(host="linux"))
    assert host["reason"] == "host_not_windows_docker"

    done = build_report(_text(), capture=_live(formal_done=True))
    assert done["reason"] == "formal_done_refused"
    assert done["formal_done"] is False
    assert done["overhead"] is None

    accepted = build_report(_text(), capture={"eng_accepts_soft_ok_formal": True})
    assert accepted["reason"] == "eng_accept_does_not_close_formal"
    assert accepted["eng_accepts_soft_ok_formal"] is False
    assert accepted["formal_done"] is False

    unit = build_report(_text(), capture=_live(metric="e2e", unit=None))
    assert unit["reason"] == "unit_required"
    assert unit["overhead"] is None

    disagreed = build_report(_text(), capture=_live(unit="ms"))
    assert disagreed["reason"] == "unit_disagrees"


def test_not_reproduced_keeps_history_and_does_not_invent_zero():
    report = build_report(
        _text(),
        capture={
            "source": "live",
            "not_reproduced": True,
            "run_id": "run-cx116-miss",
            "host": "windows_docker",
            "image": SGLANG_IMAGE,
        },
    )
    _honesty(report)
    assert report["outcome"] == "not_reproduced"
    assert report["overhead"] is None
    assert report["new_run_id"] == "run-cx116-miss"
    assert report["zero_overhead"] is False
    assert report["formal_done"] is False

    invented = build_report(
        _text(),
        capture={
            "source": "live",
            "not_reproduced": True,
            "run_id": "run-cx116-miss",
            "host": "windows_docker",
            "image": SGLANG_IMAGE,
            "overhead": "0",
        },
    )
    assert invented["reason"] == "not_reproduced_has_no_overhead_number"
    assert invented["overhead"] is None


def test_citations_name_this_lock_and_leave_prior_cards_closed():
    report = build_report(_text())
    citations = report["citations"]
    assert citations["tip"] == TIP == "539e12501305abcecd2ac2c7e6cd951412a90043"
    assert citations["tip_short"] == TIP_SHORT == "539e1250"
    assert citations["stamp_base"] == STAMP_BASE
    assert STAMP_BASE.startswith(STAMP_SHORT)
    assert citations["stamp_short"] == STAMP_SHORT == "53bb46cf"
    assert citations["lock"].endswith("ac-lock-2026-11-04-codex116-obs-host-evidence-honest.md")
    assert citations["lock_sha256"] == LOCK_SHA256
    assert citations["notion"] == NOTION
    assert citations["open_observation_row"] == ROW
    assert citations["results"].endswith("RESULTS.md")
    assert citations["labeler"].endswith("observation_dcp_overhead.py")
    assert citations["tests"].endswith("test_observation_dcp_overhead.py")
    assert citations["harness"].endswith("observation_host_evidence.py")
    assert citations["narrative"].endswith("observation-host-evidence-2026-11-04.md")
    assert citations["images"] == [SGLANG_IMAGE, VLLM_IMAGE]
    assert citations["image_order"] == "sglang_then_vllm"
    history = citations["history_only"]
    assert history["lr2_lock"].endswith("ac-lock-2026-10-30-lr2-obs-overhead.md")
    assert history["w4_3_lock"].endswith("ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md")
    assert history["joseph_formal_ac"].endswith("formal-ac-2026-11-01-joseph-codex-no-host-requested.md")
    assert history["rs9_lock"].endswith("ac-lock-2026-10-29-rs9-observation-dcp-overhead.md")
    assert "Soft-OK #124" in history["soft_ok_124"]
    assert report["lr2_clear"] == LR2_CLEAR == "obs_on_off_overhead"
    assert report["rs9_clear"] == RS9_CLEAR == "dcp_capability_and_overhead"
    assert report["w4_3_clear"] == W43_CLEAR == W43_MODULE_CLEAR == "obs_on_off_remeasure"
    assert report["clear_means"] == CLEAR_MEANS
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert report["local_only"]["pushed"] is False
    assert report["local_only"]["agentx_harness"] == "third_party/agentx-harness/"
    assert report["local_only"]["qa_packs"] == "/qa/"
    module = ROOT / "benchmarks/observation_host_evidence.py"
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "perf_benchmark" not in module.parts


def test_cli_no_probe_stays_unconfigured(tmp_path):
    output = tmp_path / "report.json"
    main(["--comparison", str(COMPARISON), "--no-probe", "--output", str(output)])
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["clear"] == "obs_host_evidence_honest"
    assert payload["reason"] == "no_host_requested"
    assert payload["host_unavailable"] is None
    assert payload["overhead"] is None
    assert payload["formal_done"] is False
    assert payload["overhead_null_is_zero"] is False
    assert payload["base_url"] is None


def test_narrative_records_this_probe_and_the_split():
    narrative = NARRATIVE.read_text(encoding="utf-8")
    for phrase in (
        TIP,
        TIP_SHORT,
        STAMP_BASE,
        STAMP_SHORT,
        CLEAR,
        CLEAR_MEANS,
        CLEAR_DOES_NOT_MEAN,
        NOTION,
        LOCK_SHA256,
        LIVE_BASE_URL,
        SGLANG_IMAGE,
        VLLM_IMAGE,
        "run-cx116-",
        "no_host_requested",
        "host_unavailable",
        "URLError: timed out",
        "2026-11-04T03:11:17+00:00",
        ROW,
        "10963",
        "11000",
        "dig HOLD",
        "HOLD squash",
        "third_party/agentx-harness/",
        "/qa/",
        "researchy/",
    ):
        assert phrase in narrative
    assert "CLEAR≠LR-2 Soft-OK reuse" in narrative
    assert "CLEAR≠no_host_requested-as-host-unavailable" in narrative
    assert "CLEAR≠null-as-zero" in narrative
    assert "CLEAR≠W4-3 Formal redo" in narrative
    assert HISTORICAL in COMPARISON.read_text(encoding="utf-8")
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "/qa/" in ignore
    assert "/third_party/agentx-harness/" in ignore


def test_configured_host_probe_does_not_invent_overhead_or_formal_done():
    report = build_report(_text(), base_url=LIVE_BASE_URL)
    _honesty(report)
    assert report["overhead"] is None
    assert report["new_run_id"] is None
    assert report["live_observation_run"] is False
    assert report["reason"] in {"host_unavailable", "service_down", "live_contrast_not_executed"}
    if report["reason"] == "host_unavailable":
        triple = report["host_unavailable"]
        assert triple["target"] == TARGET
        assert triple["probed_at"]
        assert triple["probe_result"]
        assert report["reason"] != "no_host_requested"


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
    assert counts["core"] - baseline["core"] == 0
