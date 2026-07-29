import asyncio
from dataclasses import dataclass, field


@dataclass(slots=True)
class RunState:
    tasks: set[asyncio.Task] = field(default_factory=set)
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    max_in_flight: int = 0
    max_dispatch_lag_ns: int = 0
    sessions_started: int = 0
    sessions_completed: int = 0
    sessions_failed: int = 0
    max_active_sessions: int = 0
    scheduler_wait_ns: int = 0
    unmet_permits: int = 0
    admitted: int = 0
    rejected: int = 0
    expired: int = 0
    max_event_loop_lag_ns: int = 0
    max_context_bytes: int = 0
    max_buffered_units: int = 0
    max_buffered_bytes: int = 0
    max_timer_references: int = 0
    max_session_references: int = 0


def runtime_reference_counts(runtime) -> tuple[int, int, int]:
    attempt_tasks = len(runtime.state.tasks | set(runtime.attempts))
    if hasattr(runtime, "active"):
        return (
            attempt_tasks,
            len(runtime.thinking)
            + (runtime.next_permit_offset_ns is not None)
            + (runtime.active_permit_offset_ns is not None),
            sum(
                map(
                    len,
                    (
                        runtime.active,
                        runtime.buffered,
                        runtime.ready,
                        runtime.thinking,
                        runtime.attempts,
                    ),
                )
            )
            + (runtime.permit_turn_candidate is not None),
        )
    return (
        attempt_tasks,
        len(runtime.deferred)
        + (runtime.scheduled_candidate_arrival is not None)
        + (runtime.next_permit_offset_ns is not None),
        0,
    )


def observe_runtime_references(runtime) -> None:
    _attempt_tasks, timer_references, session_references = runtime_reference_counts(runtime)
    runtime.state.max_timer_references = max(
        runtime.state.max_timer_references, timer_references
    )
    runtime.state.max_session_references = max(
        runtime.state.max_session_references, session_references
    )
