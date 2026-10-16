from copy import deepcopy
import json

import pytest

from benchmarks.observer_overhead import comparisons, invalid_reasons, main


def measurements():
    rows = []
    for repetition in range(1, 6):
        for variant in ("off", "construct", "export"):
            rows.append({
                "offered_request_rate": 20, "variant": variant, "round": repetition,
                "formal_result_claim": True, "loop_lag_p99_ms": .5,
                "trial_scheduling": {"admitted_sessions": 100, "completed_sessions": 100},
                "formal_records_after": {"sessions": 100, "terminal_sessions": 100},
                "trial_validity": {"status": "pass", "reasons": []},
                "request_rate_error_percent": 0, "started_requests_s": 20, "requests_s": 20,
                "ttft_p99_ms": 10, "tpot_p99_ms": 2, "e2e_p99_ms": 25, "cpu_seconds": 1,
                "first_body_sha256": "same-body", "environment": {"fixture_sha256": "same-fixture"},
                "trace_mode": "benchmark" if variant == "off" else "observe",
                "trace_sample_rate": 0 if variant == "off" else .1,
                "trace_export": variant != "construct",
                "trace_receiver": {"status": "matched"} if variant == "export" else None,
                "output_diagnostics": {"observer": {"complete": True, "trace_dropped": 0,
                    "trace_processed_spans": 0 if variant == "off" else 2,
                    "trace_processed_request_spans": 0 if variant == "off" else 1,
                    "trace_exported_spans": 2 if variant == "export" else 0}},
            })
    return rows


def test_single_load_point_runs_all_three_variants_and_original_gates(tmp_path, monkeypatch):
    rows = {row["variant"]: row for row in measurements()[:3]}
    calls = []

    def run_case(command, root, timeout):
        mode = command[command.index("--trace-mode") + 1]
        variant = "off" if mode == "benchmark" else "construct" if "--no-trace-export" in command else "export"
        calls.append(variant)
        return 0, json.dumps(rows[variant]), ""

    monkeypatch.setattr("benchmarks.observer_overhead.run_case", run_case)
    output = tmp_path / "single-load.json"
    assert main(["--output", str(output), "--request-rates", "20", "--sample-rate", ".1"]) == 0
    report = json.loads(output.read_text())
    assert report["settings"]["request_rates"] == [20]
    assert len(report["rounds"]) == 15
    assert all(calls.count(variant) == 5 for variant in ("off", "construct", "export"))
    assert len(report["comparisons"]) == 3
    assert all(item["pairs"] == 5 and item["verdict"] == "passed" for item in report["comparisons"])


def test_three_way_comparison_does_not_accept_missing_tpot_or_missed_load():
    rows = measurements()
    assert all(result["verdict"] == "passed" for result in comparisons(rows))
    missing = deepcopy(rows)
    missing[1]["tpot_p99_ms"] = None
    assert comparisons(missing)[0]["verdict"] == "inconclusive"
    missed = deepcopy(rows)
    missed[1]["request_rate_error_percent"] = -1.1
    assert "offered_request_rate_missed" in invalid_reasons(missed[1])
    assert comparisons(missed)[0]["verdict"] == "inconclusive"


def test_loss_and_incomplete_pairs_cannot_pass():
    rows = measurements()
    rows[2]["output_diagnostics"]["observer"]["trace_dropped"] = 1
    assert comparisons(rows)[1]["verdict"] == "inconclusive"
    assert comparisons(rows[:6])[0]["verdict"] == "inconclusive"
    assert comparisons(rows[:-1])[1]["verdict"] == "inconclusive"


def test_relative_cpu_limit_and_tail_regressions_are_not_relaxed():
    rows = measurements()
    for row in rows:
        if row["variant"] == "export":
            row["cpu_seconds"] *= 1.06
            row["tpot_p99_ms"] *= 1.03
    result = comparisons(rows)[1]
    assert result["verdict"] == "regression"
    assert set(result["regressions"]) == {"cpu_seconds", "tpot_p99_ms"}


def test_fixture_change_and_subprocess_failure_invalidate_evidence():
    rows = measurements()
    rows[1]["environment"]["fixture_sha256"] = "different-fixture"
    rows[1]["exit_code"] = 1
    result = comparisons(rows)[0]
    assert result["verdict"] == "inconclusive"
    assert any("different_or_missing_fixture_sha256" in reason for reason in result["invalid"])
    assert any("subprocess_failed" in reason for reason in result["invalid"])


def test_successful_empty_export_does_not_establish_trace_overhead():
    row = measurements()[0]
    row.update(trace_mode="observe", trace_sample_rate=.01, trace_export=True)
    assert {"no_sampled_spans_processed", "no_spans_exported"} <= set(invalid_reasons(row))
    row["trace_sample_rate"] = 0
    assert "sampling_disabled" in invalid_reasons(row)


@pytest.mark.parametrize("arguments", [
    ["--sample-rate", "0"],
    ["--request-rates", "20", "500", "20"],
])
def test_calibration_rejects_no_export_sampling_and_duplicate_evidence(tmp_path, arguments):
    with pytest.raises(SystemExit) as error:
        main(["--output", str(tmp_path / "evidence.json"), *arguments])
    assert error.value.code == 2
    assert not (tmp_path / "evidence.json").exists()


def test_average_rps_does_not_override_formal_scheduler_validity():
    rows = measurements()
    rows[1]["trial_validity"] = {"status": "indeterminate", "reasons": ["max_scheduler_lag_ms_violated"]}
    assert "load_not_qualified" in invalid_reasons(rows[1])
    assert comparisons(rows)[0]["verdict"] == "inconclusive"


def test_only_session_spans_do_not_prove_request_trace_export():
    row = measurements()[2]
    row["output_diagnostics"]["observer"]["trace_processed_request_spans"] = 0
    assert "no_request_spans_processed" in invalid_reasons(row)


@pytest.mark.parametrize("field", ["sessions", "terminal_sessions"])
def test_scheduler_counts_must_match_committed_sessions(field):
    row = measurements()[0]
    row["formal_records_after"][field] -= 1
    assert "formal_session_coverage_missing_or_mismatch" in invalid_reasons(row)


def test_missing_session_coverage_cannot_establish_formal_execution():
    row = measurements()[0]
    del row["formal_records_after"]
    assert "formal_session_coverage_missing_or_mismatch" in invalid_reasons(row)


@pytest.mark.parametrize("receiver,reason", [
    (None, "trace_receiver_unavailable"),
    ({"status": "unavailable", "reason": "external_endpoint_has_no_independent_receiver_capture"}, "trace_receiver_unavailable"),
    ({"status": "mismatch", "errors": ["sdk_exported_count_mismatch"]}, "trace_receiver_mismatch"),
])
def test_sdk_export_success_requires_independent_receiver_evidence(receiver, reason):
    row = measurements()[2]
    row["trace_receiver"] = receiver
    assert reason in invalid_reasons(row)


def test_construction_without_export_does_not_require_receiver():
    row = measurements()[1]
    assert row["trace_receiver"] is None
    assert invalid_reasons(row) == []
