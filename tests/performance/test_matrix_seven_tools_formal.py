"""MATRIX Formal: unconfigured is not probed-blocked, and null is not a pass."""

import json
from pathlib import Path

from benchmarks.competitor_random_shared import CLEAR as W41_CLEAR
from benchmarks.matrix_seven_tools_formal import (
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    HISTORY_HEADING,
    LIVE_BASE_URL,
    LOCK_SHA256,
    NOTION,
    PARENT_SHORT,
    PARENT_TIP,
    SGLANG_IMAGE,
    STAMP_BASE,
    STAMP_SHORT,
    TIP,
    TIP_SHORT,
    TOOLS,
    VLLM_IMAGE,
    build_report,
    main,
)
from benchmarks.observation_host_evidence import CLEAR as CODEX116_CLEAR


ROOT = Path(__file__).resolve().parents[2]
COMPARISON = (
    ROOT / "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md"
)
NARRATIVE = ROOT / "docs/research/matrix-seven-tools-formal-2026-11-04.md"
CLOCK = "2026-11-04T03:56:41+00:00"
TARGET = LIVE_BASE_URL + "/v1/models"
METRICS = {
    "ttft_ms": 1.0,
    "e2e_s": 2.0,
    "tpot_ms": 3.0,
    "request_rate": 0.5,
    "output_rate": 4.0,
}


def _cell(tool, run_id, **overrides):
    cell = {
        "tool": tool,
        "integrity": "passed",
        "run_id": run_id,
        "succeeded": 3,
        "failed": 1,
        "metrics": dict(METRICS),
    }
    cell.update(overrides)
    return cell


def _engine(engine, image, prefix):
    return {
        "engine": engine,
        "image": image,
        "tools": [_cell(tool, f"{prefix}{index}") for index, tool in enumerate(TOOLS)],
    }


def _live(**overrides):
    capture = {
        "source": "live",
        "host": "windows_docker",
        "model": "Qwen3.5-4B",
        "concurrency": 1,
        "eos": "natural",
        "output_cap": 128,
        "metric_window": "native_mean",
        "engines": [
            _engine("sglang", SGLANG_IMAGE, "run-matrix-sg-"),
            _engine("vllm", VLLM_IMAGE, "run-matrix-vl-"),
        ],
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
    assert report["clear"] == CLEAR == "matrix_seven_tools_formal_live"
    assert report["formal_done"] is False
    assert report["formal_soft_ok"] is False
    assert report["acceptance"] == "not_yet_accepted"
    assert report["soft_ok_closes_formal"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["eng_accepts_soft_ok_formal"] is False
    assert report["no_host_requested_is_host_unavailable"] is False
    assert report["no_host_requested_is_formal_soft_ok"] is False
    assert report["pass_rate"] is None
    assert report["pass_rate_null_is_zero"] is False
    assert report["pass_rate_null_is_pass"] is False
    assert report["null_metrics_as_zero"] is False
    assert report["null_metrics_as_pass"] is False
    assert report["matrix_reused_as_formal"] is False
    assert report["matrix_numbers_invented"] is False
    assert report["history_rewritten"] is False
    assert report["matrix_executed"] is False
    assert report["competitors_started"] is False
    assert report["w4_1_redone"] is False
    assert report["wave3_redone"] is False
    assert report["wave4_redone"] is False
    assert report["lr_redone"] is False
    assert report["codex116_redone"] is False
    assert report["squash_hold"] is True
    assert report["dig_hold"] is True


def test_unconfigured_is_not_host_unavailable_and_null_is_not_a_pass():
    transport = _Down()
    report = build_report("placeholder", transport=transport, clock=lambda: CLOCK)
    _honesty(report)
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "no_host_requested"
    assert report["host_evidence"] == "unconfigured"
    assert report["host_unavailable"] is None
    assert report["new_run_ids"] is None
    assert report["service"]["probed"] is False
    assert report["service"]["probed_at"] is None
    assert report["service"]["target"] is None
    assert report["service"]["probe_result"] is None
    assert report["service"]["host_unavailable"] is False
    assert report["service"]["formal_soft_ok"] is False
    assert report["service"]["competitors_started"] is False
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
    assert report["history_present"] is True
    assert report["outcome"] == "blocked_on_host"
    assert report["reason"] == "host_unavailable"
    assert report["host_evidence"] == "probed_host_unavailable"
    assert report["soft_ok"] is True
    assert report["soft_ok_label"] == "blocked_on_host"
    assert report["formal_soft_ok"] is False
    assert report["host_unavailable"] == {
        "probed_at": CLOCK,
        "target": TARGET,
        "probe_result": "TimeoutError: timed out",
    }
    assert transport.url == TARGET
    assert report["service"]["new_run_ids"] is None
    assert report["required_host"]["executed"] is False
    assert report["required_host"]["images"] == [SGLANG_IMAGE, VLLM_IMAGE]
    assert report["required_host"]["image_order"] == "sglang_then_vllm"


def test_http_errors_stay_service_down_and_an_open_port_starts_no_matrix():
    down = build_report(_text(), base_url=LIVE_BASE_URL, transport=_Status(503), clock=lambda: CLOCK)
    _honesty(down)
    assert down["reason"] == "service_down"
    assert down["host_unavailable"] is None
    assert down["service"]["probed"] is True
    assert down["service"]["probe_result"] == "http_503"
    assert down["service"]["target"] == TARGET
    assert down["pass_rate"] is None

    up = build_report(_text(), base_url=LIVE_BASE_URL, transport=_Status(200), clock=lambda: CLOCK)
    _honesty(up)
    assert up["outcome"] == "live_contrast_not_executed"
    assert up["reason"] == "live_contrast_not_executed"
    assert up["soft_ok_label"] is None
    assert up["host_unavailable"] is None
    assert up["service"]["probe_result"] == "http_200"
    assert up["new_run_ids"] is None
    assert up["service"]["matrix_executed"] is False
    assert up["service"]["competitors_started"] is False


def test_host_unavailable_without_probe_provenance_is_refused():
    missing = build_report(_text(), capture={"source": "host_unavailable"})
    _honesty(missing)
    assert missing["outcome"] == "rejected"
    assert missing["reason"] == "host_unavailable_requires_probe"
    assert missing["host_unavailable"] is None
    assert missing["pass_rate"] is None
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
    assert supplied["formal_done"] is False
    assert supplied["new_run_ids"] is None


def test_no_host_requested_is_not_unavailable_or_formal_proof():
    mixed = build_report(
        _text(),
        capture={"source": "live", "reason": "no_host_requested", "host_unavailable": True},
    )
    assert mixed["reason"] == "no_host_requested_is_not_host_unavailable"
    assert mixed["host_unavailable"] is None
    assert mixed["no_host_requested_is_host_unavailable"] is False
    assert mixed["pass_rate"] is None
    assert mixed["formal_done"] is False
    assert mixed["formal_soft_ok"] is False

    prior = build_report(_text(), capture={"source": "no_host_requested"})
    assert prior["reason"] == "no_host_requested_is_not_formal_proof"
    assert prior["formal_soft_ok"] is False

    blocked = build_report(_text(), capture={"source": "blocked_on_host"})
    assert blocked["reason"] == "blocked_on_host_alone_is_not_formal_proof"


def test_history_sources_are_not_this_formal():
    cases = (
        ("matrix", "soft_ok_matrix_is_not_this_formal"),
        ("soft_ok_matrix", "soft_ok_matrix_is_not_this_formal"),
        ("seven_tool", "soft_ok_matrix_is_not_this_formal"),
        ("2026-10-28", "soft_ok_matrix_is_not_this_formal"),
        ("w4-1", "w4_1_is_not_this_card"),
        ("competitor_random_shared", "w4_1_is_not_this_card"),
        ("w3-4", "wave3_is_not_this_card"),
        ("w3-7", "wave3_is_not_this_card"),
        ("wave-3", "wave3_is_not_this_card"),
        ("w4-2", "wave4_is_not_this_card"),
        ("w4-3", "wave4_is_not_this_card"),
        ("wave-4", "wave4_is_not_this_card"),
        ("lr-1", "lr_is_not_this_card"),
        ("lr2", "lr_is_not_this_card"),
        ("lr-3", "lr_is_not_this_card"),
        ("#116", "codex116_is_not_this_card"),
        ("obs_host_evidence_honest", "codex116_is_not_this_card"),
        ("dig", "out_of_scope"),
        ("homepage", "out_of_scope"),
        ("weekly", "out_of_scope"),
    )
    for source, reason in cases:
        report = build_report(_text(), capture={"source": source, "pass_rate": None})
        assert report["reason"] == reason
        assert report["formal_done"] is False
        assert report["pass_rate"] is None
        assert report["w4_1_redone"] is False
        assert report["matrix_reused_as_formal"] is False

    reused = build_report(_text(), capture={"source": "live", "reused_matrix": True})
    assert reused["reason"] == "soft_ok_matrix_is_not_this_formal"


def test_null_is_not_a_pass_and_rates_are_not_invented():
    claimed = build_report(_text(), capture=_live(conclusion="null is zero"))
    assert claimed["reason"] == "null_is_not_pass"
    assert claimed["pass_rate"] is None
    assert claimed["pass_rate_null_is_zero"] is False
    assert claimed["formal_done"] is False

    rate = build_report(_text(), capture=_live(pass_rate=1))
    assert rate["reason"] == "invented_pass_rate"
    assert rate["pass_rate"] is None
    assert rate["matrix_numbers_invented"] is False

    words = build_report(_text(), capture=_live(note="missing is pass"))
    assert words["reason"] == "null_is_not_pass"


def test_live_matrix_records_labels_and_does_not_close_formal():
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
    assert report["outcome"] == "live_remeasure_recorded"
    assert report["host_evidence"] == "measured_matrix"
    assert report["soft_ok"] is False
    assert report["formal_done"] is False
    assert report["pass_rate"] is None
    assert report["tool_set"] == list(TOOLS)
    assert report["gaps"] == []
    assert len(report["new_run_ids"]) == 14
    assert report["new_run_ids"][0] == "run-matrix-sg-0"
    assert report["conditions"]["eos"] == "natural"
    assert report["conditions"]["output_cap"] == 128
    assert report["host_unavailable"] is None
    assert report["service"]["reason"] == "host_unavailable"
    assert report["image_verified"] is False
    assert report["required_host"]["executed"] is False
    assert report["history_present"] is True
    assert "16/16" in _text()
    assert report["pass_rate"] is None

    named = _live(eng_named=True)
    for engine, prefix in zip(named["engines"], ("run-eng-sg-", "run-eng-vl-"), strict=True):
        for index, cell in enumerate(engine["tools"]):
            cell["run_id"] = f"{prefix}{index}"
    accepted = build_report(_text(), capture=named)
    assert accepted["outcome"] == "live_remeasure_recorded"
    assert accepted["formal_done"] is False
    assert accepted["eng_accepts_soft_ok_formal"] is False
    assert accepted["pass_rate"] is None


def test_gaps_stay_labeled_and_a_subset_must_be_documented():
    capture = _live()
    for engine in capture["engines"]:
        engine["tools"][4] = {"tool": "aisbench", "integrity": "missing"}
        engine["tools"][5] = {
            "tool": "guidellm",
            "integrity": "indeterminate",
            "run_id": "run-matrix-" + engine["engine"] + "-gap",
        }
    report = build_report(_text(), capture=capture)
    _honesty(report)
    assert report["outcome"] == "live_remeasure_recorded"
    assert report["pass_rate"] is None
    labels = {(item["engine"], item["tool"]): item["integrity"] for item in report["gaps"]}
    assert labels[("sglang", "aisbench")] == "missing"
    assert labels[("vllm", "guidellm")] == "indeterminate"
    missing = [
        cell for cell in report["live"]["cells"]
        if cell["tool"] == "aisbench"
    ]
    assert all(cell["succeeded"] is None and cell["metrics"] is None for cell in missing)
    assert "aisbench" in report["tool_set"]

    zero = _live()
    zero["engines"][0]["tools"][4] = {
        "tool": "aisbench",
        "integrity": "missing",
        "succeeded": 0,
    }
    assert build_report(_text(), capture=zero)["reason"] == "null_metric_is_not_zero"

    omitted = _live()
    omitted["engines"][0]["tools"] = omitted["engines"][0]["tools"][:-1]
    assert build_report(_text(), capture=omitted)["reason"] == "tool_omitted"

    unlabeled = _live()
    unlabeled["engines"][0]["tools"][0].pop("metrics")
    assert build_report(_text(), capture=unlabeled)["reason"] == "unlabeled_metrics"

    bare = _live(eos=None)
    assert build_report(_text(), capture=bare)["reason"] == "eos_unlabeled"

    quiet = _live()
    for engine in quiet["engines"]:
        quiet_tool = {
            "tool": "aiperf",
            "integrity": "not_in_scope",
            "documented_as": "Eng left AIPerf out of this subset",
        }
        engine["tools"][6] = quiet_tool
    assert build_report(_text(), capture=quiet)["reason"] == "eng_scope_required"
    quiet["scoped_by"] = "eng"
    scoped = build_report(_text(), capture=quiet)
    _honesty(scoped)
    assert scoped["outcome"] == "live_remeasure_recorded"
    assert "aiperf" not in scoped["tool_set"]
    assert scoped["gaps"][0]["documented_as"] == "Eng left AIPerf out of this subset"
    assert scoped["pass_rate"] is None

    sglang_only = _live(engine_scope="sglang", scoped_by="eng")
    sglang_only["engines"] = sglang_only["engines"][:1]
    single = build_report(_text(), capture=sglang_only)
    assert single["outcome"] == "live_remeasure_recorded"
    assert single["live"]["engines"] == ["sglang"]
    assert single["formal_done"] is False
    assert len(single["new_run_ids"]) == 7


def test_old_run_ids_images_and_close_flags_are_refused():
    published = _live()
    published["engines"][0]["tools"][0]["run_id"] = "run-2809493ebe78"
    assert build_report(_text(), capture=published)["reason"] == "published_run_is_not_this_formal"

    wave4 = _live()
    wave4["engines"][0]["tools"][0]["run_id"] = "run-w4-aaa"
    refused = build_report(_text(), capture=wave4)
    assert refused["reason"] == "w4_1_run_is_not_this_card"
    assert refused["w4_1_redone"] is False

    plain = _live()
    plain["engines"][0]["tools"][0]["run_id"] = "run-live-sg"
    assert build_report(_text(), capture=plain)["reason"] == "matrix_run_id_required"

    image = _live()
    image["engines"][0]["image"] = "other:latest"
    assert build_report(_text(), capture=image)["reason"] == "image_not_xuanyuan"

    host = _live(host="linux")
    assert build_report(_text(), capture=host)["reason"] == "host_not_windows_docker"

    done = build_report(_text(), capture=_live(formal_done=True))
    assert done["reason"] == "formal_done_refused"
    assert done["formal_done"] is False
    assert done["pass_rate"] is None

    soft = build_report(_text(), capture=_live(formal_soft_ok=True))
    assert soft["reason"] == "formal_done_refused"
    assert soft["formal_soft_ok"] is False

    accepted = build_report(_text(), capture={"eng_accepts_soft_ok_formal": True})
    assert accepted["reason"] == "eng_accept_does_not_close_formal"
    assert accepted["eng_accepts_soft_ok_formal"] is False
    assert accepted["formal_done"] is False

    rewrite = build_report(_text(), capture=_live(history_rewritten=True))
    assert rewrite["reason"] == "history_rewrite_refused"
    assert rewrite["history_rewritten"] is False


def test_not_reproduced_keeps_history_and_does_not_invent_a_rate():
    report = build_report(
        _text(),
        capture={
            "source": "live",
            "not_reproduced": True,
            "run_id": "run-matrix-miss",
            "host": "windows_docker",
            "image": SGLANG_IMAGE,
        },
    )
    _honesty(report)
    assert report["outcome"] == "not_reproduced"
    assert report["pass_rate"] is None
    assert report["new_run_id"] == "run-matrix-miss"
    assert report["formal_done"] is False

    invented = build_report(
        _text(),
        capture={
            "source": "live",
            "not_reproduced": True,
            "run_id": "run-matrix-miss",
            "host": "windows_docker",
            "image": SGLANG_IMAGE,
            "engines": [],
        },
    )
    assert invented["reason"] == "not_reproduced_has_no_matrix"
    assert invented["pass_rate"] is None


def test_citations_name_this_lock_and_leave_prior_cards_closed():
    report = build_report(_text())
    citations = report["citations"]
    assert citations["tip"] == TIP == "93f7ba3904b10c25f80b48e621b896dd6d2427a4"
    assert citations["tip_short"] == TIP_SHORT == "93f7ba39"
    assert citations["parent_tip"] == PARENT_TIP
    assert PARENT_TIP.startswith(PARENT_SHORT)
    assert citations["stamp_base"] == STAMP_BASE
    assert STAMP_BASE.startswith(STAMP_SHORT)
    assert citations["lock"].endswith("ac-lock-2026-11-04-matrix-seven-tools-formal-live.md")
    assert citations["lock_sha256"] == LOCK_SHA256
    assert citations["notion"] == NOTION
    assert citations["history_heading"] == HISTORY_HEADING
    assert citations["results"].endswith("RESULTS.md")
    assert citations["sglang_matrix"].endswith("sglang_seven_tool_results.md")
    assert citations["vllm_matrix"].endswith("vllm_seven_tool_results.md")
    assert citations["harness"].endswith("matrix_seven_tools_formal.py")
    assert citations["narrative"].endswith("matrix-seven-tools-formal-2026-11-04.md")
    assert citations["images"] == [SGLANG_IMAGE, VLLM_IMAGE]
    assert citations["image_order"] == "sglang_then_vllm"
    assert citations["run_id_prefix"] == "run-matrix-"
    assert citations["tools"] == list(TOOLS)
    assert citations["adapters"]["perf-benchmark"].endswith("ours.py")
    assert citations["adapters"]["sglang-bench"].endswith("sglang_native.py")
    assert citations["adapters"]["orchestrator"].endswith("compare.py")
    history = citations["history_only"]
    assert "另盖章" in history["wave3_epic_out"]
    assert history["w4_1_lock"].endswith("ac-lock-2026-11-01-w4-1-competitor-random-shared.md")
    assert history["w4_1_clear"] == W41_CLEAR == "competitor_random_shared"
    assert history["codex116_clear"] == CODEX116_CLEAR == "obs_host_evidence_honest"
    assert history["joseph_formal_ac"].endswith(
        "formal-ac-2026-11-01-joseph-codex-no-host-requested.md"
    )
    assert "Soft-OK #124" in history["soft_ok_124"]
    assert report["clear_means"] == CLEAR_MEANS
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert report["w4_1_clear"] == W41_CLEAR
    assert report["clear"] != W41_CLEAR
    assert report["clear"] != CODEX116_CLEAR
    assert report["local_only"]["pushed"] is False
    assert report["local_only"]["agentx_harness"] == "third_party/agentx-harness/"
    assert report["local_only"]["qa_packs"] == "/qa/"
    module = ROOT / "benchmarks/matrix_seven_tools_formal.py"
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "101.808" not in text
    assert "6.67%" not in text
    assert "perf_benchmark" not in module.parts
    for line in text.splitlines():
        if line.startswith(("import ", "from ")):
            assert "cross_tool_runners" not in line
            assert "real_serving_validation" not in line


def test_cli_no_probe_stays_unconfigured(tmp_path):
    output = tmp_path / "report.json"
    main(["--comparison", str(COMPARISON), "--no-probe", "--output", str(output)])
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["clear"] == "matrix_seven_tools_formal_live"
    assert payload["reason"] == "no_host_requested"
    assert payload["host_unavailable"] is None
    assert payload["pass_rate"] is None
    assert payload["formal_done"] is False
    assert payload["formal_soft_ok"] is False
    assert payload["pass_rate_null_is_zero"] is False
    assert payload["base_url"] is None
    assert payload["new_run_ids"] is None


def test_narrative_records_this_probe_and_the_split():
    narrative = NARRATIVE.read_text(encoding="utf-8")
    for phrase in (
        TIP,
        TIP_SHORT,
        PARENT_TIP,
        PARENT_SHORT,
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
        "run-matrix-",
        "no_host_requested",
        "host_unavailable",
        "URLError: timed out",
        CLOCK,
        "原始七工具结果",
        "10963",
        "11000",
        "dig HOLD",
        "HOLD squash",
        "third_party/agentx-harness/",
        "/qa/",
        "researchy/",
        "formal_done",
    ):
        assert phrase in narrative
    assert "CLEAR≠Soft-OK MATRIX reuse" in narrative
    assert "CLEAR≠invent-pass" in narrative
    assert "CLEAR≠null→0" in narrative
    assert "CLEAR≠W4-1 Formal redo" in narrative
    assert "Soft-OK≠Formal" in narrative
    assert HISTORY_HEADING in "\n" + _text()
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "/qa/" in ignore
    assert "/third_party/agentx-harness/" in ignore


def test_configured_host_probe_does_not_invent_a_pass_rate_or_formal_done():
    report = build_report(_text(), base_url=LIVE_BASE_URL)
    _honesty(report)
    assert report["pass_rate"] is None
    assert report["new_run_ids"] is None
    assert report["matrix_executed"] is False
    assert report["competitors_started"] is False
    assert report["reason"] in {"host_unavailable", "service_down", "live_contrast_not_executed"}
    if report["reason"] == "host_unavailable":
        triple = report["host_unavailable"]
        assert triple["target"] == TARGET
        assert triple["probed_at"]
        assert triple["probe_result"]
        assert report["reason"] != "no_host_requested"
