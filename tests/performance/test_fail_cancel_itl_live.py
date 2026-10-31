"""LR-3: a live fail/cancel population and per-interval ITL, not RS-12 labels."""

import json
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import URLError

import pytest

from benchmarks.fail_cancel_itl import CLEAR as RS12_CLEAR
from benchmarks.fail_cancel_itl import EVENT_TOKEN_SENTENCE, KEPT_PHRASE, STILL_MISSING
from benchmarks.fail_cancel_itl_live import (
    CARD,
    CLEAR,
    CLEAR_DOES_NOT_MEAN,
    CLEAR_MEANS,
    EXPECTED_MODEL,
    LIVE_BASE_URL,
    TIP,
    WAVE,
    build_parser,
    build_report,
    is_output_event,
    main,
    rebuild_itl,
    record_live_contrast,
)


ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "benchmarks/real_serving_validation_2026_10_28"
COMPARISON = VALIDATION / "comparison_tables_and_open_issues.md"
RESULTS = VALIDATION / "RESULTS.md"
LOCK = ROOT / "researchy/ac-lock-2026-10-31-lr3-fail-cancel-itl.md"
NARRATIVE = ROOT / "docs/research/fail-cancel-itl-live-2026-10-31.md"
MAP = ROOT / "researchy/real-serving-open-issues-map-2026-10-28.md"
RS12_LOCK = ROOT / "researchy/ac-lock-2026-10-29-rs12-fail-cancel-itl.md"
RS12_MODULE = ROOT / "benchmarks/fail_cancel_itl.py"
RS12_NARRATIVE = ROOT / "docs/research/fail-cancel-itl-2026-10-29.md"
OPEN_ROW = "真实失败/取消统计与 ITL 细分核验"


class _Down:
    def models(self, _base_url):
        raise URLError("down")

    def chat(self, *_args, **_kwargs):
        raise AssertionError("chat must not run when the host is down")


class _Up:
    def __init__(self):
        self.chats = 0

    def models(self, _base_url):
        return {"status": 200, "model_ids": [EXPECTED_MODEL]}

    def chat(self, *_args, **_kwargs):
        self.chats += 1
        raise AssertionError("probe-only must not chat")


class _Cohort:
    """Two successes, two client cancels, one dedicated failure."""

    def models(self, _base_url):
        return {"status": 200, "model_ids": [EXPECTED_MODEL]}

    def chat(self, _base_url, body, *, cancel_after_events):
        if body["model"] != EXPECTED_MODEL:
            return {"outcome": "failed", "http_status": 404, "events_ns": []}
        if cancel_after_events:
            return {"outcome": "cancelled", "http_status": 200, "events_ns": [1_000]}
        return {
            "outcome": "succeeded",
            "http_status": 200,
            "events_ns": [1_000, 5_000_000, 9_000_000],
        }


def _live(**overrides):
    capture = {
        "source": "live",
        "run_id": "run-lr3live01",
        "model": EXPECTED_MODEL,
        "admitted": 5,
        "succeeded": 2,
        "failed": 1,
        "cancelled": 2,
        "intervals_ms": ["4", "4.999", "4", "4.999"],
        "cancel_kind": "client_abort_after_first_output_event",
        "fail_kind": "dedicated_unknown_model",
    }
    capture.update(overrides)
    return capture


@pytest.fixture(scope="module")
def comparison_text():
    return COMPARISON.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def report(comparison_text):
    return build_report(comparison_text)


def test_default_report_measures_nothing_and_does_not_close_the_card(report):
    assert report["card"] == CARD == "LR-3"
    assert report["wave"] == WAVE == "W3-3"
    assert report["tip"] == TIP == "3e880173fd6b5fd6ed3ebafc3a288d85e5bfb068"
    assert report["clear"] == CLEAR == "fail_cancel_itl_live"
    assert report["clear_means"] == CLEAR_MEANS
    assert "new run id" in report["clear_means"]
    assert report["clear_does_not_mean"] == CLEAR_DOES_NOT_MEAN
    assert "Soft-OK blocked_on_host alone closes Formal LR-3" in CLEAR_DOES_NOT_MEAN
    assert report["outcome"] == "blocked_on_host"
    assert report["acceptance"] == "not_yet_accepted"
    assert report["formal_done"] is False
    assert report["soft_ok"] is True
    assert report["soft_ok_closes_lr3"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["eng_allows_blocked_on_host_as_done"] is False
    assert report["rs12_soft_ok_redone"] is False
    assert report["rs12_clear"] == RS12_CLEAR == "fail_cancel_and_itl"
    assert report["formula_changed"] is False
    assert report["history_rewritten"] is False
    assert report["product_bug"] is False
    assert report["dig_hold"] is True
    assert report["wave2_reopened"] is False
    assert report["published_all_success_is_this_contrast"] is False
    assert report["event_vs_token_itl_non_bug"] is True
    assert report["fail_rate"] is None
    assert report["cancel_rate"] is None
    assert report["itl_p50"] is None
    assert report["itl_p99"] is None
    assert report["itl_stddev"] is None
    assert report["new_run_id"] is None
    assert report["intervals_ms"] is None
    assert report["evidence_recorded"] is False
    assert report["live"] is None
    assert report["live_base_url"] == LIVE_BASE_URL == "http://100.113.93.11:30000"
    assert report["scope"] == "LR-3/W3-3"
    assert report["gap_row_present"] is True
    check = report["required_live_contrast"]
    assert check["role"] == "required_not_measured"
    assert check["executed"] is False
    assert check["measured"] is False
    assert check["fail_rate"] is None
    assert check["itl_p99"] is None
    assert check["new_run_id"] is None
    assert STILL_MISSING in check["phrase"]
    assert report["service"]["reason"] == "no_host_requested"
    assert report["service"]["new_run_id"] is None
    assert report["service"]["fail_rate"] is None
    assert report["service"]["soft_ok_closes_lr3"] is False


def test_citations_name_the_open_row_and_the_rs12_prior(report):
    citations = report["citations"]
    assert citations["tip"] == TIP
    assert citations["notion"].endswith("40991aaf20ca81deb04ded8c493fcd10")
    assert citations["lock"].endswith("ac-lock-2026-10-31-lr3-fail-cancel-itl.md")
    assert citations["comparison"].endswith("comparison_tables_and_open_issues.md")
    assert citations["open_fail_cancel_itl_row"] == OPEN_ROW
    assert citations["results"].endswith("RESULTS.md")
    assert citations["map"].endswith("real-serving-open-issues-map-2026-10-28.md")
    assert citations["gather"] == (
        "benchmarks/real_serving_validation_2026_10_28/RESULTS.md",
        "benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md",
        "benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md",
        "benchmarks/real_serving_validation_2026_10_28/natural_eos_control_results.md",
        "benchmarks/real_serving_validation_2026_10_28/failed_facts_audit.md",
    )
    assert citations["rs12_lock"].endswith("ac-lock-2026-10-29-rs12-fail-cancel-itl.md")
    assert citations["rs12_labeler"].endswith("fail_cancel_itl.py")
    assert citations["live_host"] == LIVE_BASE_URL
    assert citations["configured_model"] == EXPECTED_MODEL
    for path in (RESULTS, COMPARISON, MAP, RS12_LOCK, RS12_NARRATIVE, RS12_MODULE):
        assert path.is_file()


def test_published_history_stays_and_is_not_a_measured_rate(report, comparison_text):
    before = COMPARISON.read_bytes()
    again = build_report(comparison_text)
    assert COMPARISON.read_bytes() == before
    assert OPEN_ROW in comparison_text
    assert KEPT_PHRASE in comparison_text
    assert STILL_MISSING in comparison_text
    assert report["gap_row_present"] is True
    assert again["fail_rate"] is None
    assert again["itl_p99"] is None
    assert report["kept_published_summary"] == KEPT_PHRASE
    assert report["still_missing"] == STILL_MISSING
    assert report["history_rewritten"] is False


def test_unreachable_host_leaves_rates_empty_and_does_not_close_lr3(comparison_text):
    report = build_report(
        comparison_text,
        base_url="http://100.113.93.11:30000",
        transport=_Down(),
        execute=True,
    )
    assert report["outcome"] == "blocked_on_host"
    assert report["service"]["reason"] == "host_unavailable"
    assert report["service"]["label"] == "blocked_on_host"
    assert report["formal_done"] is False
    assert report["soft_ok_closes_lr3"] is False
    assert report["blocked_on_host_closes_formal"] is False
    assert report["fail_rate"] is None
    assert report["cancel_rate"] is None
    assert report["itl_p50"] is None
    assert report["itl_p99"] is None
    assert report["itl_stddev"] is None
    assert report["new_run_id"] is None
    assert report["service"]["new_run_id"] is None
    assert report["evidence_recorded"] is False
    assert report["required_live_contrast"]["role"] == "required_not_measured"
    assert report["live"] is None
    assert report["rs12_soft_ok_redone"] is False


def test_open_port_without_execute_does_not_paint_green(comparison_text):
    transport = _Up()
    report = build_report(
        comparison_text,
        base_url=LIVE_BASE_URL,
        transport=transport,
        execute=False,
    )
    assert report["outcome"] == "live_contrast_not_executed"
    assert report["service"]["reason"] == "live_contrast_not_executed"
    assert transport.chats == 0
    assert report["fail_rate"] is None
    assert report["cancel_rate"] is None
    assert report["itl_p99"] is None
    assert report["new_run_id"] is None
    assert report["formal_done"] is False
    assert report["evidence_recorded"] is False


def test_http_error_on_models_is_service_down(comparison_text):
    class _Status:
        def models(self, _base_url):
            return {"status": 503, "model_ids": []}

    report = build_report(
        comparison_text, base_url=LIVE_BASE_URL, transport=_Status(), execute=True
    )
    assert report["outcome"] == "blocked_on_host"
    assert report["service"]["reason"] == "service_down"
    assert report["fail_rate"] is None
    assert report["itl_stddev"] is None
    assert report["new_run_id"] is None


def test_dedicated_cohort_records_nonzero_population_and_rebuilt_itl(comparison_text):
    report = build_report(
        comparison_text, base_url=LIVE_BASE_URL, transport=_Cohort(), execute=True
    )
    assert report["outcome"] == "live_contrast_recorded"
    assert report["evidence_recorded"] is True
    assert report["formal_done"] is False
    assert report["soft_ok_closes_lr3"] is False
    assert report["acceptance"] == "not_yet_accepted"
    assert report["population_nonzero"] is True
    assert report["itl_rebuilt"] is True
    assert report["fail_rate"] == "0.2"
    assert report["cancel_rate"] == "0.4"
    assert report["new_run_id"].startswith("run-")
    assert len(report["new_run_id"]) >= 8
    assert report["intervals_ms"] == ["4.999", "4", "4.999", "4"]
    rebuilt = rebuild_itl(report["intervals_ms"])
    assert report["itl_p50"] == rebuilt["itl_p50"]
    assert report["itl_p99"] == rebuilt["itl_p99"]
    assert report["itl_stddev"] == rebuilt["itl_stddev"]
    assert rebuilt["itl_rebuilt"] is True
    assert report["product_bug"] is False
    assert report["event_vs_token_itl_non_bug"] is True
    assert report["formula_changed"] is False
    assert report["rs12_soft_ok_redone"] is False
    live = report["live"]
    assert live["verdict"] == "live_contrast_recorded"
    assert live["admitted"] == 5
    assert live["failed"] == 1
    assert live["cancelled"] == 2
    assert live["succeeded"] == 2
    assert live["interval_kind"] == "event_itl"
    assert live["event_itl_denominator"] == "N_events−1"
    assert live["token_itl_denominator"] == "completion_tokens−1"
    assert live["cancel_kind"] == "client_abort_after_first_output_event"
    assert live["fail_kind"] == "dedicated_unknown_model"
    assert live["model"] == EXPECTED_MODEL
    assert live["formal_done"] is False
    assert report["required_live_contrast"]["measured"] is False
    assert report["published_all_success_is_this_contrast"] is False


def test_all_success_cohort_does_not_invent_a_zero_rate(comparison_text):
    class _Success:
        def models(self, _base_url):
            return {"status": 200, "model_ids": [EXPECTED_MODEL]}

        def chat(self, _base_url, body, *, cancel_after_events):
            if cancel_after_events or body["model"] != EXPECTED_MODEL:
                return {"outcome": "incomplete", "http_status": 200, "events_ns": []}
            return {"outcome": "succeeded", "http_status": 200, "events_ns": [10, 2_000_000]}

    report = build_report(
        comparison_text, base_url=LIVE_BASE_URL, transport=_Success(), execute=True
    )
    assert report["population_nonzero"] is False
    assert report["fail_rate"] is None
    assert report["cancel_rate"] is None
    assert report["outcome"] != "live_contrast_recorded"
    assert report["formal_done"] is False
    assert report["evidence_recorded"] is False
    if report["itl_rebuilt"]:
        assert report["intervals_ms"]
        assert report["itl_p50"] == rebuild_itl(report["intervals_ms"])["itl_p50"]
        assert report["new_run_id"].startswith("run-")
    else:
        assert report["itl_p50"] is None
        assert report["itl_p99"] is None
        assert report["itl_stddev"] is None


def test_rs12_source_and_invented_numbers_are_dropped(comparison_text):
    soft = record_live_contrast(_live(source="rs12_soft_ok", fail_rate="0.2", itl_p99="9"))
    assert soft["verdict"] == "rejected"
    assert soft["reason"] == "rs12_soft_ok_is_not_live"
    assert soft["fail_rate"] is None
    assert soft["itl_p99"] is None
    assert soft["new_run_id"] is None
    assert "0.2" not in json.dumps(soft)
    invented = record_live_contrast({"source": "live", "fail_rate": 0, "cancel_rate": 0})
    assert invented["reason"] == "invented_fail_cancel_rate"
    assert invented["fail_rate"] is None
    assert invented["cancel_rate"] is None
    percentile = record_live_contrast(
        {"source": "live", "itl_p50": "4.5", "itl_p99": "12.5", "itl_stddev": "1.25"}
    )
    assert percentile["reason"] == "invented_itl"
    assert percentile["itl_p50"] is None
    assert percentile["itl_p99"] is None
    assert percentile["itl_stddev"] is None
    dumped = json.dumps(percentile)
    assert "4.5" not in dumped
    assert "12.5" not in dumped
    assert "1.25" not in dumped
    words = record_live_contrast(
        {"source": "live", "conclusion": "fail rate is 0 because every request succeeded"}
    )
    assert words["reason"] == "invented_fail_cancel_rate"
    done = record_live_contrast({"source": "live", "claim": "全成功即失败取消已验收"})
    assert done["reason"] == "success_only_is_not_fail_cancel_done"
    assert done["fail_rate"] is None
    report = build_report(comparison_text, capture={"source": "rs12_soft_ok", "fail_rate": "0.5"})
    assert report["outcome"] == "rejected"
    assert report["fail_rate"] is None
    assert report["formal_done"] is False
    assert report["rs12_soft_ok_redone"] is False


def test_live_capture_exposes_rebuilt_intervals_without_closing_formal():
    recorded = record_live_contrast(_live(formal_done=True, product_bug=False))
    assert recorded["verdict"] == "live_contrast_recorded"
    assert recorded["measured"] is True
    assert recorded["formal_done"] is False
    assert recorded["soft_ok_closes_lr3"] is False
    assert recorded["acceptance"] == "not_yet_accepted"
    assert recorded["fail_rate"] == "0.2"
    assert recorded["cancel_rate"] == "0.4"
    assert recorded["new_run_id"] == "run-lr3live01"
    rebuilt = rebuild_itl(["4", "4.999", "4", "4.999"])
    assert recorded["itl_p50"] == rebuilt["itl_p50"]
    assert recorded["itl_p99"] == rebuilt["itl_p99"]
    assert recorded["itl_stddev"] == rebuilt["itl_stddev"]
    assert recorded["intervals_ms"] == ["4", "4.999", "4", "4.999"]
    assert recorded["per_interval_persisted"] is True
    assert recorded["product_bug"] is False
    assert recorded["event_vs_token_itl_non_bug"] is True
    assert recorded["formula_changed"] is False
    assert recorded["rs12_soft_ok_redone"] is False
    agreed = record_live_contrast(
        _live(
            fail_rate="0.2",
            cancel_rate="0.4",
            itl_p50=rebuilt["itl_p50"],
            itl_p99=rebuilt["itl_p99"],
            itl_stddev=rebuilt["itl_stddev"],
        )
    )
    assert agreed["verdict"] == "live_contrast_recorded"
    disagree = record_live_contrast(_live(itl_p99="999"))
    assert disagree["reason"] == "declared_itl_disagrees"
    assert disagree["itl_p99"] is None
    assert disagree["fail_rate"] is None
    assert "999" not in json.dumps(disagree)
    rate = record_live_contrast(_live(fail_rate="0.9"))
    assert rate["reason"] == "declared_rate_disagrees"
    assert rate["fail_rate"] is None


def test_event_itl_mismatch_formula_and_history_flags_do_not_change_the_contract():
    bug = record_live_contrast(_live(product_bug=True, itl_p99="8"))
    assert bug["reason"] == "mismatch_is_not_a_product_bug"
    assert bug["product_bug"] is False
    assert bug["fix_applied"] is False
    assert bug["itl_p99"] is None
    words = record_live_contrast(
        {"source": "live", "claim": "Event-ITL vs token-ITL mismatch is a product bug"}
    )
    assert words["reason"] == "mismatch_is_not_a_product_bug"
    assert words["product_bug"] is False
    honest = record_live_contrast({"source": "live", "conclusion": EVENT_TOKEN_SENTENCE})
    assert honest["verdict"] == "fail_cancel_contrast_pending"
    assert honest["product_bug"] is False
    assert honest["event_vs_token_itl_non_bug"] is True
    formula = record_live_contrast(_live(change_formula=True))
    assert formula["reason"] == "formula_change_out"
    assert formula["formula_changed"] is False
    assert formula["itl_p50"] is None
    shrink = record_live_contrast({"source": "live", "shrink_core": True})
    assert shrink["reason"] == "soft_core_shrink_out"
    dig = record_live_contrast({"source": "live", "reopen_dig": True})
    assert dig["reason"] == "dig_hold"
    rewrite = record_live_contrast(_live(rewrite_history=True, fail_rate="0.2"))
    assert rewrite["reason"] == "history_rewrite_forbidden"
    assert rewrite["history_rewritten"] is False
    assert rewrite["fail_rate"] is None
    redo = record_live_contrast({"source": "live", "redo_rs12": True})
    assert redo["reason"] == "rs12_soft_ok_is_not_live"
    closes = record_live_contrast({"source": "live", "claim": "blocked_on_host closes Formal LR-3"})
    assert closes["reason"] == "blocked_on_host_does_not_close"
    assert closes["formal_done"] is False
    assert closes["blocked_on_host_closes_formal"] is False


def test_not_reproduced_and_inexact_intervals_invent_nothing():
    absent = record_live_contrast(
        {"source": "live", "contrast_reproduced": False, "run_id": "run-missing1"}
    )
    assert absent["verdict"] == "not_reproduced"
    assert absent["reason"] == "dedicated_contrast_not_reproduced"
    assert absent["fail_rate"] is None
    assert absent["itl_p99"] is None
    assert absent["new_run_id"] is None
    assert "run-missing1" not in json.dumps(absent)
    smuggled = record_live_contrast({"source": "live", "reproduced": False, "itl_p50": "8"})
    assert smuggled["reason"] == "invented_itl"
    assert smuggled["itl_p50"] is None
    fuzzy = record_live_contrast(_live(intervals_ms=[1.5, 2.5]))
    assert fuzzy["reason"] == "itl_not_exact"
    assert fuzzy["itl_p50"] is None
    assert "1.5" not in json.dumps(fuzzy)
    missing_id = record_live_contrast(_live(run_id=""))
    assert missing_id["reason"] == "new_run_id_required"
    assert missing_id["fail_rate"] is None
    estimate = record_live_contrast(_live(source="estimate"))
    assert estimate["reason"] == "estimate_is_not_measured"
    assert estimate["measured"] is False


def test_output_event_mask_matches_the_published_rule():
    assert is_output_event({"content": "hi"}) is True
    assert is_output_event({"content": ""}) is True
    assert is_output_event({"role": "assistant", "content": ""}) is False
    assert is_output_event({"reasoning_content": ""}) is False
    assert is_output_event({"reasoning_content": "想"}) is True
    assert is_output_event({"reasoning": "x"}) is True
    assert is_output_event({"tool_calls": []}) is False
    assert is_output_event({"tool_calls": [{"index": 0}]}) is True
    assert is_output_event({"function_call": {}}) is False
    assert is_output_event({"function_call": {"name": "a"}}) is True
    assert is_output_event({"refusal": ""}) is False
    assert is_output_event({}) is False
    assert is_output_event(None) is False


def test_one_interval_does_not_become_a_percentile():
    single = record_live_contrast(
        _live(
            admitted=2,
            succeeded=0,
            failed=1,
            cancelled=1,
            intervals_ms=["4"],
        )
    )
    assert single["population_nonzero"] is True
    assert single["fail_rate"] == "0.5"
    assert single["cancel_rate"] == "0.5"
    assert single["itl_rebuilt"] is False
    assert single["itl_p50"] is None
    assert single["itl_p99"] is None
    assert single["itl_stddev"] is None
    assert single["verdict"] == "fail_cancel_recorded_itl_pending"
    assert single["per_interval_persisted"] is True
    assert rebuild_itl(["4"])["reason"] == "insufficient_samples"
    assert rebuild_itl([])["itl_p50"] is None


def test_parser_defaults_to_the_live_host_and_main_unreachable_invents_nothing(tmp_path, capsys):
    args = build_parser().parse_args([])
    assert args.base_url == LIVE_BASE_URL
    assert args.no_execute is False
    output = tmp_path / "report.json"
    main(
        [
            "--base-url",
            "http://127.0.0.1:9",
            "--output",
            str(output),
            "--comparison",
            str(COMPARISON),
        ]
    )
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["clear"] == "fail_cancel_itl_live"
    assert report["base_url"] == "http://127.0.0.1:9"
    assert report["live_base_url"] == LIVE_BASE_URL
    assert report["outcome"] == "blocked_on_host"
    assert report["service"]["reason"] == "host_unavailable"
    assert report["fail_rate"] is None
    assert report["cancel_rate"] is None
    assert report["itl_p50"] is None
    assert report["itl_p99"] is None
    assert report["itl_stddev"] is None
    assert report["new_run_id"] is None
    assert report["formal_done"] is False
    assert report["soft_ok_closes_lr3"] is False
    assert report["dig_hold"] is True
    assert report["rs12_soft_ok_redone"] is False
    printed = json.loads(capsys.readouterr().out)
    assert printed["outcome"] == "blocked_on_host"
    assert printed["fail_rate"] is None
    assert printed["new_run_id"] is None


def test_local_server_contrast_persists_intervals_from_the_wire():
    frames = []

    def add(delta):
        payload = json.dumps({"choices": [{"delta": delta}]}, ensure_ascii=False).encode()
        frames.append(b"data: " + payload + b"\n\n")

    add({"role": "assistant", "content": ""})
    add({"content": "one"})
    add({"content": "two"})
    add({"content": "three"})
    frames.append(b"data: [DONE]\n\n")
    body = b"".join(frames)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = json.dumps({"object": "list", "data": [{"id": EXPECTED_MODEL}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length).decode("utf-8"))
            if request["model"] != EXPECTED_MODEL:
                error = b'{"error":{"message":"missing model","type":"not_found"}}'
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(error)))
                self.end_headers()
                self.wfile.write(error)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                return

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        report = build_report(COMPARISON.read_text(encoding="utf-8"), base_url=base, execute=True)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    assert report["outcome"] == "live_contrast_recorded"
    assert report["fail_rate"] == "0.2"
    assert report["cancel_rate"] == "0.4"
    assert report["live"]["succeeded"] == 2
    assert report["live"]["failed"] == 1
    assert report["live"]["cancelled"] == 2
    assert len(report["intervals_ms"]) == 4
    for item in report["intervals_ms"]:
        assert Decimal(item) >= 0
    rebuilt = rebuild_itl(report["intervals_ms"])
    assert report["itl_p50"] == rebuilt["itl_p50"]
    assert report["itl_p99"] == rebuilt["itl_p99"]
    assert report["itl_stddev"] == rebuilt["itl_stddev"]
    assert report["new_run_id"].startswith("run-")
    assert report["formal_done"] is False
    assert report["soft_ok_closes_lr3"] is False
    assert report["product_bug"] is False
    assert report["required_live_contrast"]["role"] == "required_not_measured"


def test_lock_narrative_and_map_record_the_same_contract():
    lock = LOCK.read_text(encoding="utf-8")
    narrative = NARRATIVE.read_text(encoding="utf-8")
    mapped = MAP.read_text(encoding="utf-8")
    for document in (lock, narrative, mapped):
        assert TIP in document
        assert "fail_cancel_itl_live" in document
        assert CLEAR_MEANS in document
        assert CLEAR_DOES_NOT_MEAN in document
        assert "40991aaf20ca81deb04ded8c493fcd10" in document
        assert LIVE_BASE_URL in document
        assert "blocked_on_host" in document
        assert "required_not_measured" in document
        assert "event_vs_token_itl_non_bug" in document
        assert "rs12_soft_ok_is_not_live" in document or "RS-12 Soft-OK" in document
    assert "does not merge" in lock
    assert "dig HOLD" in lock
    assert "Eng HOLD" in lock
    assert "## LR-3 / W3-3 — live fail/cancel population and per-interval ITL" in mapped
    assert "## RS-12 — fail/cancel population and per-interval ITL" in mapped
    assert KEPT_PHRASE in narrative
    assert "formal_done" in narrative
    module = ROOT / "benchmarks/fail_cancel_itl_live.py"
    text = module.read_text(encoding="utf-8")
    assert "import perf_benchmark" not in text
    assert "perf_benchmark" not in module.parts
    rs12 = RS12_MODULE.read_text(encoding="utf-8")
    assert 'CLEAR = "fail_cancel_and_itl"' in rs12
    assert "fail_cancel_itl_live" not in rs12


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
