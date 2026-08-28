"""historical-replay Workload Plugin owns resolution (TDD seam)."""

from __future__ import annotations

from perf_benchmark.engine.kernel.trial import HistoricalArrival
from perf_benchmark.scheduling.specs import HistoricalReplayConfig


def test_historical_replay_plugin_resolves_time_scale_literals() -> None:
    from perf_benchmark.engine.resolution.workload import resolve_historical_replay

    resolved = resolve_historical_replay(
        HistoricalReplayConfig(
            time_scale=2.0,
            max_in_flight_requests=5,
            duration_s=3.0,
        )
    )
    assert resolved.admission_name == "always-admit"
    assert resolved.max_in_flight == 5
    assert resolved.duration_s == 3.0
    assert isinstance(resolved.arrival, HistoricalArrival)
    assert resolved.arrival.time_scale == 2.0
    assert resolved.identity_items == (
        ("time_scale", 2.0),
        ("max_in_flight_requests", 5),
        ("duration_s", 3.0),
    )
