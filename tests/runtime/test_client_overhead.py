"""Client overhead calibration against a fixed TTFT/ITL mock."""
import json
from types import SimpleNamespace

import pytest

from benchmarks import client_overhead
from benchmarks.client_overhead import annotate, calibrate, main, strip_overhead


def test_strip_overhead_annotates_without_replacing_the_measured_value():
    annotated = strip_overhead(78.0, 28.0)
    assert annotated["measured_ms"] == 78.0
    assert annotated["stripped_ms"] == 50.0
    assert annotated["availability"] == "estimated"
    assert annotated["formal_metric"] == "unchanged"


def test_strip_overhead_rejects_non_finite_values():
    with pytest.raises(ValueError, match="finite"):
        strip_overhead(float("nan"), 1.0)


def test_annotate_shifts_summary_by_p50_schedule_error():
    annotated = annotate(
        {"mean_ms": 51.2, "p50_ms": 50.4, "p99_ms": 52.0, "n": 3, "min_ms": 50.1, "max_ms": 52.0},
        50.0,
    )
    assert annotated["client_overhead_ms"] == pytest.approx(0.4)
    assert annotated["stripped_ms"]["p50_ms"] == pytest.approx(50.0)
    assert annotated["stripped_ms"]["mean_ms"] == pytest.approx(50.8)
    assert annotated["formal_metric"] == "unchanged"


def test_annotate_cli_strips_a_measured_report(tmp_path, capsys):
    measured = tmp_path / "measured.json"
    calibration = tmp_path / "calibration.json"
    measured.write_text(json.dumps({"ttft_ms": 78.0, "itl_ms": 12.0}))
    calibration.write_text(json.dumps({
        "ttft_overhead_ms": 28.0,
        "itl_overhead_ms": 1.5,
    }))
    assert main(["--annotate", str(measured), "--calibration", str(calibration)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["formal_metric"] == "unchanged"
    assert payload["ttft"]["stripped_ms"] == pytest.approx(50.0)
    assert payload["itl"]["stripped_ms"] == pytest.approx(10.5)
    assert payload["ttft"]["measured_ms"] == 78.0


async def test_concurrency_1_error_is_under_1ms():
    report = await calibrate([1], requests=8)
    level = report["levels"][0]
    assert level["gate"]["passed"], json.dumps(level, indent=2)
    assert abs(level["error_vs_schedule_ms"]["ttft"]["p50_ms"]) < 1
    assert abs(level["error_vs_schedule_ms"]["itl"]["p50_ms"]) < 1
    assert level["annotation"]["ttft"]["stripped_ms"]["p50_ms"] == pytest.approx(50.0)
    assert level["annotation"]["ttft"]["formal_metric"] == "unchanged"
    assert report["formal_metrics"] == "unchanged"


@pytest.mark.parametrize("wake_delay_ns", [0, 2_000_000])
def test_mock_keeps_deadline_when_selector_wakes_late(monkeypatch, wake_delay_ns):
    now = 0

    def clock():
        nonlocal now
        sampled = now
        now += 1_000
        return sampled

    monkeypatch.setattr(client_overhead, "perf_counter_ns", clock)
    mock = client_overhead._Mock.__new__(client_overhead._Mock)
    deadline = 50_000_000
    mock._heap = [(deadline, 1, 1)]
    mock._conns = {1: SimpleNamespace(token=1, closed=False, blocked=False)}
    emitted = []
    mock._emit = lambda connection: emitted.append(now)
    for _ in range(3):
        timeout = mock._wait_timeout()
        if timeout:
            now += round(timeout * 1e9) + wake_delay_ns
        mock._fire()
        if emitted:
            break

    assert len(emitted) == 1
    assert 0 <= emitted[0] - deadline < 1_000_000


async def test_concurrency_1000_beats_documented_python_bench_magnitude():
    report = await calibrate([1000], requests=1000)
    level = report["levels"][0]
    assert level["failed"] == 0, level.get("failure_samples")
    assert level["gate"]["passed"], json.dumps(level, indent=2)
    assert level["error_vs_schedule_ms"]["ttft"]["p50_ms"] < 28
    assert abs(level["error_vs_schedule_ms"]["itl"]["p50_ms"]) < 28
