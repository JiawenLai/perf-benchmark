"""fixed-active-sessions Workload Plugin owns session-capacity resolution (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.core.models import ReadyDispatch
from perf_benchmark.scheduling.models import FixedActiveSessionsConfig


def test_fixed_active_sessions_resolver_lives_in_workload_plugin_package() -> None:
    from perf_benchmark.plugins.workload.fixed_active_sessions import policies

    module = inspect.getmodule(policies.resolve_fixed_active_sessions)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.workload.fixed_active_sessions"
    )


def test_fixed_active_sessions_plugin_resolves_session_literals() -> None:
    from perf_benchmark.plugins.workload.fixed_active_sessions.policies import (
        resolve_fixed_active_sessions,
    )
    from perf_benchmark.scheduling.models import ZeroThinkTimeConfig

    resolved = resolve_fixed_active_sessions(
        FixedActiveSessionsConfig(
            active_sessions=3,
            max_in_flight_requests=6,
            think_time=ZeroThinkTimeConfig(),
            skip_first_turn=True,
            max_request_turns=4,
            ready_selection=ReadyDispatch.ROUND_ROBIN,
            session_reselection_probability=0.25,
            duration_s=2.5,
        )
    )
    assert resolved.active_sessions == 3
    assert resolved.max_in_flight == 6
    assert resolved.skip_first_turn is True
    assert resolved.max_request_turns == 4
    assert resolved.ready_selection == ReadyDispatch.ROUND_ROBIN
    assert resolved.session_reselection_probability == 0.25
    assert resolved.duration_s == 2.5
