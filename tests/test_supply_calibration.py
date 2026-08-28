from __future__ import annotations

from perf_benchmark.application.preparation.supply_calibration import _expected_rows_per_s
from perf_benchmark.core.errors import SupplyCalibrationError
from perf_benchmark.scheduling.specs import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    RequestRateConfig,
)
from perf_benchmark.tui.errors import format_tui_error


def test_closed_loop_expected_rows_scale_with_concurrency() -> None:
    small = 100.0
    assert _expected_rows_per_s(FixedConcurrencyConfig(concurrency=1), small, 10) == 1_000.0
    assert _expected_rows_per_s(FixedConcurrencyConfig(concurrency=2), small, 10) == 2_000.0
    assert _expected_rows_per_s(FixedConcurrencyConfig(concurrency=64), small, 10) == 20_000.0


def test_large_payload_lowers_closed_loop_expected_rows() -> None:
    assert _expected_rows_per_s(FixedConcurrencyConfig(concurrency=8), 32 * 1024, 10) == 2_000.0
    assert _expected_rows_per_s(FixedConcurrencyConfig(concurrency=8), 512 * 1024, 10) == 100.0


def test_session_expected_rows_scale_with_active_sessions() -> None:
    small = 100.0
    workload = FixedActiveSessionsConfig(
        active_sessions=2,
        max_in_flight_requests=2,
        think_time={"kind": "zero"},
    )
    assert _expected_rows_per_s(workload, small, 10) == 2_000.0


def test_open_loop_expected_rows_use_configured_rate() -> None:
    workload = RequestRateConfig(
        request_rate=12.5,
        max_in_flight_requests=8,
    )
    assert _expected_rows_per_s(workload, 100.0, 10) == 12.5


def test_format_tui_error_explains_supply_calibration() -> None:
    text = format_tui_error(
        SupplyCalibrationError(
            "Data Supply Envelope calibration failed: "
            "rows=8786/s required=40000/s, bytes=4.0 MiB/s required=18.4 MiB/s"
        )
    )
    assert "8786/s" in text
    assert "client-side" in text
    assert "prefetch_units" in text
