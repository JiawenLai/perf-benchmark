from __future__ import annotations
import asyncio
import math
import random
from collections import deque
from dataclasses import dataclass
from perf_benchmark.core.events import (
    SessionCompleted,
    SessionFailed,
    SessionReady,
)
from perf_benchmark.core.models import ConversationTraceRef
from perf_benchmark.core.runtime import RequestOutcome
from perf_benchmark.engine.session import (
    AppendActualOutputPolicy,
    RecordedContextPolicy,
)
@dataclass(frozen=True, slots=True)
class LegacyClientLanesController:
    clients: int
    per_client_request_rate: float
    max_active_sessions_per_client: int
    conversation_sampling: str
    seed: int
    context: RecordedContextPolicy | AppendActualOutputPolicy
    skip_first_turn: bool = False
    max_request_turns: int | None = None
    first_turn_state: None = None
    def __post_init__(self) -> None:
        if self.clients <= 0 or self.max_active_sessions_per_client <= 0:
            raise ValueError("legacy lane limits must be positive")
        if self.per_client_request_rate <= 0:
            raise ValueError("legacy per-client request rate must be positive")
        if self.conversation_sampling not in {"round-robin", "random"}:
            raise ValueError("legacy conversation sampling must be round-robin or random")
async def run_legacy_client_lanes(engine, run_id, trial_id, cursor, controller, state):
    lanes = [
        asyncio.create_task(
            _run_lane(engine, run_id, trial_id, cursor, controller, state, lane)
        )
        for lane in range(controller.clients)
    ]
    try:
        await asyncio.gather(*lanes)
    except BaseException:
        for task in lanes:
            task.cancel()
        await asyncio.gather(*lanes, return_exceptions=True)
        raise
async def _run_lane(engine, run_id, trial_id, cursor, controller, state, lane):
    active = {}
    order = deque()
    rng = random.Random(controller.seed + lane)
    while active or not cursor.exhausted():
        while (
            len(active) < controller.max_active_sessions_per_client
            and not cursor.exhausted()
        ):
            units = await engine._fetch_units(cursor, 1)
            if not units:
                break
            unit = units[0]
            if not isinstance(unit, ConversationTraceRef):
                raise TypeError("legacy client lanes require conversation traces")
            runtime = await engine._begin_session(
                run_id, trial_id, cursor, controller, state, unit
            )
            if runtime is None:
                continue
            session_id = runtime.session_id
            active[session_id] = runtime
            order.append(session_id)
            state.active_sessions += 1
            state.max_active_sessions = max(
                state.max_active_sessions, state.active_sessions
            )
        if not active:
            await asyncio.sleep(0)
            continue
        if controller.conversation_sampling == "round-robin":
            session_id = order.popleft()
        else:
            session_id = rng.choice(tuple(active))
            order.remove(session_id)
        runtime = active[session_id]
        spec = await engine._schedule_session_request(
            run_id, trial_id, cursor, controller, runtime
        )
        turn = runtime.current_turn
        assert turn is not None
        state.current_in_flight += 1
        state.max_in_flight = max(state.max_in_flight, state.current_in_flight)
        try:
            result = await engine._execute(run_id, trial_id, spec)
        finally:
            state.current_in_flight -= 1
        engine._record_result(state, result)
        if result.outcome is not RequestOutcome.SUCCESS:
            state.sessions_failed += 1
            state.active_sessions -= 1
            active.pop(session_id)
            await engine.publisher.publish(
                run_id,
                trial_id,
                SessionFailed(session_id, runtime.turns_completed, result.error_code),
            )
        else:
            runtime.turns_completed += 1
            controller.context.on_result(runtime.context_state, turn, result)
            runtime.next_ordinal += 1
            if runtime.next_ordinal >= runtime.end_ordinal:
                state.sessions_completed += 1
                state.active_sessions -= 1
                active.pop(session_id)
                await engine.publisher.publish(
                    run_id,
                    trial_id,
                    SessionCompleted(session_id, runtime.turns_completed),
                )
            else:
                order.append(session_id)
                next_turn = await engine._fetch_turn(
                    cursor, runtime.ref.unit_id, runtime.next_ordinal
                )
                await engine.publisher.publish(
                    run_id, trial_id, SessionReady(session_id, next_turn.turn_id)
                )
        if math.isfinite(controller.per_client_request_rate):
            delay_ns = int(
                rng.expovariate(controller.per_client_request_rate) * 1e9
            )
            await engine.clock.sleep_until(engine.clock.monotonic_ns() + delay_ns)
