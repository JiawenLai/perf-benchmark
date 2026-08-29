from __future__ import annotations

import logging

from perf_benchmark.engine.resolution.workload import resolve_workload
from perf_benchmark.scheduling.specs import (
    FixedActiveSessionsConfig,
    FixedConcurrencyConfig,
    ZeroThinkTimeConfig,
)


_LOGGER = "perf_benchmark.engine.resolution.workload"


def _resolution_message(caplog) -> str:
    return next(
        record.getMessage()
        for record in caplog.records
        if record.name == _LOGGER
        and record.getMessage().startswith("workload_resolution_complete")
    )


def test_independent_workload_log_omits_session_capacity(caplog) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)

    resolve_workload(FixedConcurrencyConfig(concurrency=2, duration_s=120))

    message = _resolution_message(caplog)
    assert "max_in_flight=2" in message
    assert "max_active_sessions" not in message


def test_session_workload_log_includes_both_capacities(caplog) -> None:
    caplog.set_level(logging.INFO, logger=_LOGGER)

    resolve_workload(
        FixedActiveSessionsConfig(
            active_sessions=2,
            max_in_flight_requests=4,
            think_time=ZeroThinkTimeConfig(),
            duration_s=120,
        )
    )

    message = _resolution_message(caplog)
    assert "max_in_flight=4" in message
    assert "max_active_sessions=2" in message
