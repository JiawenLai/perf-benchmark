from __future__ import annotations

import uuid

from perf_benchmark.application.phase_execution import FirstTurnPreparation
from perf_benchmark.application.sweep import TrialPlan
from perf_benchmark.config import (
    AppendActualOutputContextConfig,
    EffectiveConfig,
    FixedActiveSessionsConfig,
)
from perf_benchmark.results.session_warmup import FirstTurnStateStore


def legacy_first_turn_preparation(
    plan: TrialPlan,
    config: EffectiveConfig,
) -> FirstTurnPreparation:
    workload = plan.workload
    warmup_workload = FixedActiveSessionsConfig(
        active_sessions=getattr(
            workload,
            "active_sessions",
            getattr(workload, "max_active_sessions", None),
        ),
        max_in_flight_requests=workload.max_in_flight_requests,
        think_time={"kind": "zero"},
        context=AppendActualOutputContextConfig(max_mb=workload.context.max_mb),
        max_request_turns=1,
    )
    state = FirstTurnStateStore(
        config.dataset.work_dir / f"first-turn-{uuid.uuid4().hex}.db"
    )
    return FirstTurnPreparation(
        state,
        warmup_workload,
        plan.rank_count,
        state.finish,
        state.close,
    )
