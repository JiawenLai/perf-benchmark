"""session-request-rate Workload Plugin owns open-loop session resolution (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.core.models import ArrivalKind, ReadyDispatch
from perf_benchmark.scheduling.models import SessionRequestRateConfig


def test_session_request_rate_resolver_lives_in_workload_plugin_package() -> None:
    from perf_benchmark.plugins.workload.session_request_rate import policies

    module = inspect.getmodule(policies.resolve_session_request_rate)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.workload.session_request_rate"
    )


def test_session_request_rate_plugin_resolves_rate_literals() -> None:
    from perf_benchmark.plugins.workload.session_request_rate.policies import (
        resolve_session_request_rate,
    )
    from perf_benchmark.scheduling.models import (
        WeightedReadyVsNewAdmissionConfig,
        ZeroThinkTimeConfig,
    )

    resolved = resolve_session_request_rate(
        SessionRequestRateConfig(
            request_rate=12.0,
            arrival=ArrivalKind.POISSON,
            max_active_sessions=5,
            max_in_flight_requests=10,
            think_time=ZeroThinkTimeConfig(),
            session_admission=WeightedReadyVsNewAdmissionConfig(
                ready_weight=1.0,
                new_session_weight=1.0,
            ),
            ready_selection=ReadyDispatch.ROUND_ROBIN,
            session_reselection_probability=0.1,
            burstiness=1.5,
            skip_first_turn=False,
            max_request_turns=8,
            duration_s=9.0,
        )
    )
    assert resolved.request_rate == 12.0
    assert resolved.arrival == ArrivalKind.POISSON
    assert resolved.max_active_sessions == 5
    assert resolved.max_in_flight == 10
    assert resolved.admission_name == "weighted-ready-vs-new"
    assert resolved.ready_selection == ReadyDispatch.ROUND_ROBIN
    assert resolved.session_reselection_probability == 0.1
    assert resolved.burstiness == 1.5
    assert resolved.skip_first_turn is False
    assert resolved.max_request_turns == 8
    assert resolved.duration_s == 9.0
