from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from perf_benchmark.core.events import ClientLagSampled, PermitCreated, PermitUnmet
from perf_benchmark.core.models import ChatInput, IndependentRequest, Message, RequestTemplate
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.arrival import (
    HistoricalReplayController,
    RequestRateArrival,
    RequestRateController,
)
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.load_engine import LoadEngine


class FakeClock:
    def __init__(self) -> None:
        self.now = 0

    def monotonic_ns(self) -> int:
        return self.now

    async def sleep_until(self, due_ns: int) -> None:
        self.now = max(self.now, due_ns)
        await asyncio.sleep(0)


class UnitCursor:
    def __init__(self, created_seconds: list[int]) -> None:
        self.units = [
            IndependentRequest(
                unit_id=f"unit-{index}",
                request=RequestTemplate(
                    source_request_id=f"source-{index}",
                    input=ChatInput(messages=(Message("user", str(index)),)),
                    expected_input_tokens=1,
                    max_output_tokens=1,
                    historical_created_at=datetime.fromtimestamp(created, tz=timezone.utc),
                ),
            )
            for index, created in enumerate(created_seconds)
        ]
        self.position = 0

    def fetch_units(self, max_units: int, max_bytes: int):
        result = self.units[self.position : self.position + max_units]
        self.position += len(result)
        return result

    def exhausted(self) -> bool:
        return self.position == len(self.units)


class TrackingClient:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.dispatch_times: list[int] = []

    async def execute(self, spec, observer):
        now = self.clock.monotonic_ns()
        self.dispatch_times.append(now)
        await asyncio.sleep(0)
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=now,
            started_offset_ns=now,
            first_output_offset_ns=now,
            completed_offset_ns=now + 1,
            completion_tokens=1,
        )


class BlockingTrackingClient(TrackingClient):
    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock)
        self.release = asyncio.Event()

    async def execute(self, spec, observer):
        now = self.clock.monotonic_ns()
        self.dispatch_times.append(now)
        await self.release.wait()
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=now,
            started_offset_ns=now,
            first_output_offset_ns=now,
            completed_offset_ns=self.clock.monotonic_ns(),
            completion_tokens=1,
        )


def _engine(client, clock, events=None):
    ids = iter(f"id-{index}" for index in range(1000))
    publisher = EventPublisher(
        events.append if events is not None else lambda _event: None,
        id_factory=lambda: next(ids),
    )
    return LoadEngine(
        client,
        publisher,
        id_factory=lambda: next(ids),
        clock=clock,
    )


def test_request_rate_rejects_rates_above_nanosecond_resolution() -> None:
    with pytest.raises(ValueError, match="nanosecond timer resolution"):
        RequestRateArrival(request_rate=1_000_000_001)
    with pytest.raises(ValueError, match="nanosecond timer resolution"):
        RequestRateController(request_rate=1_000_000_001, max_in_flight=1)


@pytest.mark.asyncio
async def test_deterministic_request_rate_uses_absolute_due_times() -> None:
    clock = FakeClock()
    client = TrackingClient(clock)
    events = []

    result = await _engine(client, clock, events).run(
        run_id="run",
        trial_id="trial",
        cursor=UnitCursor([0, 0, 0, 0]),
        controller=RequestRateController(
            request_rate=2,
            arrival="deterministic",
            max_in_flight=10,
        ),
    )

    assert client.dispatch_times == [0, 500_000_000, 1_000_000_000, 1_500_000_000]
    assert result.total == 4
    assert result.unmet_permits == 0
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(offset, 0) for offset in (0, 500_000_000, 1_000_000_000, 1_500_000_000)
    ]


@pytest.mark.asyncio
async def test_unmet_rate_permits_expire_without_debt_or_burst() -> None:
    clock = FakeClock()
    client = BlockingTrackingClient(clock)
    controller = RequestRateController(
        request_rate=10,
        arrival="deterministic",
        max_in_flight=1,
        duration_s=0.31,
    )
    events = []
    engine_task = asyncio.create_task(
        _engine(client, clock, events).run(
            run_id="run",
            trial_id="trial",
            cursor=UnitCursor([0] * 10),
            controller=controller,
        )
    )

    while controller.unmet_permits < 3:
        await asyncio.sleep(0)
    client.release.set()
    result = await engine_task

    assert client.dispatch_times == [0]
    assert result.total == 1
    assert result.unmet_permits == 3
    assert len([event for event in events if isinstance(event.payload, PermitCreated)]) == 4
    unmet = [event.payload for event in events if isinstance(event.payload, PermitUnmet)]
    assert [item.due_offset_ns for item in unmet] == [100_000_000, 200_000_000, 300_000_000]
    assert {item.reason for item in unmet} == {"max_in_flight"}


@pytest.mark.asyncio
async def test_poisson_arrival_is_reproducible_from_seed() -> None:
    first = RequestRateController(
        request_rate=4,
        arrival="poisson",
        max_in_flight=10,
        seed=2024,
    )
    second = RequestRateController(
        request_rate=4,
        arrival="poisson",
        max_in_flight=10,
        seed=2024,
    )

    assert [first.next_due_ns() for _ in range(5)] == [second.next_due_ns() for _ in range(5)]


@pytest.mark.asyncio
async def test_historical_replay_scales_relative_request_times() -> None:
    clock = FakeClock()
    client = TrackingClient(clock)
    events = []

    result = await _engine(client, clock, events).run(
        run_id="run",
        trial_id="trial",
        cursor=UnitCursor([100, 104, 110]),
        controller=HistoricalReplayController(
            time_scale=2,
            max_in_flight=10,
        ),
    )

    assert client.dispatch_times == [0, 2_000_000_000, 5_000_000_000]
    assert result.total == 3
    assert result.max_dispatch_lag_ns == 0
    assert [event.payload for event in events if isinstance(event.payload, ClientLagSampled)] == [
        ClientLagSampled(offset, 0) for offset in (0, 2_000_000_000, 5_000_000_000)
    ]
