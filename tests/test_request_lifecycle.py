from __future__ import annotations

import pytest

from perf_benchmark.core.runtime import (
    RequestLifecycle,
    RequestLifecycleState,
)


def test_request_lifecycle_supports_defer_then_success() -> None:
    transitions = []
    lifecycle = RequestLifecycle(
        "request",
        lambda request_id, previous, current: transitions.append((request_id, previous, current)),
    )

    for state in (
        RequestLifecycleState.READY,
        RequestLifecycleState.ADMISSION_PENDING,
        RequestLifecycleState.DEFERRED,
        RequestLifecycleState.READY,
        RequestLifecycleState.ADMISSION_PENDING,
        RequestLifecycleState.ADMITTED,
        RequestLifecycleState.SCHEDULED,
        RequestLifecycleState.IN_FLIGHT,
        RequestLifecycleState.SUCCEEDED,
    ):
        lifecycle.transition(state)

    assert lifecycle.state is RequestLifecycleState.SUCCEEDED
    assert transitions[-1][0] == "request"


def test_request_lifecycle_rejects_invalid_and_terminal_transitions() -> None:
    lifecycle = RequestLifecycle("request")

    with pytest.raises(ValueError, match="pending.*scheduled"):
        lifecycle.transition(RequestLifecycleState.SCHEDULED)

    lifecycle.transition(RequestLifecycleState.READY)
    lifecycle.transition(RequestLifecycleState.ADMISSION_PENDING)
    lifecycle.transition(RequestLifecycleState.REJECTED)
    with pytest.raises(ValueError, match="rejected.*ready"):
        lifecycle.transition(RequestLifecycleState.READY)
