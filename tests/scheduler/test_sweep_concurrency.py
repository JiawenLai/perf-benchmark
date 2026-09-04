from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

import pytest

from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.contracts.stages import TrialExecution
from perf_benchmark.plugins.scheduler.sweep_concurrency import (
    SweepConcurrencyScheduler,
)


async def _empty() -> AsyncIterator[Session]:
    if False:
        yield None


class Runner:
    async def run(self, session):
        pass

    async def cancel(self, session, reason):
        pass


async def test_sweep_opens_repetitions_strictly_in_order(stage_context) -> None:
    opened = []
    active = 0

    class Trials:
        @asynccontextmanager
        async def open(self, spec, policy=None):
            nonlocal active
            assert active == 0
            active += 1
            opened.append(spec)
            try:
                yield TrialExecution(
                    Trial(
                        id=f"trial-{len(opened)}",
                        name=spec.name,
                        parameters=dict(spec.parameters),
                    ),
                    _empty(),
                    Runner(),
                )
            finally:
                active -= 1

    ctx = stage_context(
        "scheduler",
        {"concurrencies": [1, 4], "repetitions": 2},
        Run(name="sweep"),
    )
    await SweepConcurrencyScheduler().schedule(Trials(), ctx)

    assert [item.name for item in opened] == [
        "concurrency-1-repetition-1",
        "concurrency-1-repetition-2",
        "concurrency-4-repetition-1",
        "concurrency-4-repetition-2",
    ]
    assert [item.parameters for item in opened] == [
        {
            "concurrency": 1,
            "repetition": 1,
            "expected_repetitions": 2,
            "sweep_point_id": "concurrency-1",
        },
        {
            "concurrency": 1,
            "repetition": 2,
            "expected_repetitions": 2,
            "sweep_point_id": "concurrency-1",
        },
        {
            "concurrency": 4,
            "repetition": 1,
            "expected_repetitions": 2,
            "sweep_point_id": "concurrency-4",
        },
        {
            "concurrency": 4,
            "repetition": 2,
            "expected_repetitions": 2,
            "sweep_point_id": "concurrency-4",
        },
    ]
    assert active == 0


@pytest.mark.parametrize(
    "settings, message",
    [
        ({"concurrencies": []}, "non-empty"),
        ({"concurrencies": [0]}, "positive"),
        ({"concurrencies": [1, 1]}, "duplicates"),
        ({"concurrencies": [True]}, "positive"),
        ({"concurrencies": [1], "repetitions": 0}, "repetitions"),
        ({"concurrencies": [1], "repetitions": True}, "repetitions"),
    ],
)
async def test_sweep_rejects_invalid_settings(
    stage_context,
    settings,
    message,
) -> None:
    ctx = stage_context("scheduler", settings, Run(name="sweep"))
    with pytest.raises(ValueError, match=message):
        await SweepConcurrencyScheduler().schedule(object(), ctx)
