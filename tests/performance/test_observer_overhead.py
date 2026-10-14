from copy import deepcopy

import pytest

from benchmarks.observer_overhead import comparisons, invalid_reasons, main


def measurements():
    rows = []
    for repetition in range(1, 6):
        for variant in ("off", "construct", "export"):
            rows.append({
                "offered_request_rate": 20, "variant": variant, "round": repetition,
                "formal_result_claim": True, "loop_lag_p99_ms": .5,
                "trial_validity": {"status": "pass", "reasons": []},
                "request_rate_error_percent": 0, "started_requests_s": 20, "requests_s": 20,
                "ttft_p99_ms": 10, "tpot_p99_ms": 2, "e2e_p99_ms": 25, "cpu_seconds": 1,
                "first_body_sha256": "same-body", "environment": {"fixture_sha256": "same-fixture"},
                "trace_mode": "benchmark" if variant == "off" else "observe",
                "trace_sample_rate": 0 if variant == "off" else .1,
                "trace_export": variant != "construct",
                "output_diagnostics": {"observer": {"complete": True, "trace_dropped": 0,
                    "trace_processed_spans": 0 if variant == "off" else 2,
                    "trace_processed_request_spans": 0 if variant == "off" else 1,
                    "trace_exported_spans": 2 if variant == "export" else 0}},
            })
    return rows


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
