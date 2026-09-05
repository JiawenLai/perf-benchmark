import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "observation_comparison", Path(__file__).resolve().parents[2] / "benchmarks/observation.py",
)
assert SPEC is not None and SPEC.loader is not None
BENCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BENCH)


@pytest.mark.parametrize("case,expected", [
    ("unchanged", "passed"), ("regression", "regression"),
    ("noise", "inconclusive"), ("invalid_baseline", "inconclusive"),
])
def test_paired_comparison_preserves_noise_and_invalid_baseline(case, expected):
    rows = []
    for repetition in range(5):
        for variant in ("baseline", "off", "on"):
            row = {
                "concurrency": 32, "chunks": 64, "round": repetition, "variant": variant,
                "guards": [], "requests_s": 100, "ttft_p99_ms": 100, "e2e_p99_ms": 100,
            }
            if variant == "on":
                if case == "regression":
                    row["requests_s"] = 90
                if case == "noise":
                    row["ttft_p99_ms"] += [-5, 5, -4, 4, 0][repetition]
            if case == "invalid_baseline" and variant == "baseline":
                row["guards"] = ["writer_errors"]
            rows.append(row)
    comparison = next(value for value in BENCH.compare(rows)
                      if value["reference"] == "baseline" and value["candidate"] == "on")
    assert comparison["verdict"] == expected
    assert comparison["pairs"] == 5
    assert len(comparison["deltas"]["ttft_p99_ms"]["round_percent_changes"]) == 5
