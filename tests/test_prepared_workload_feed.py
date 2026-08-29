from __future__ import annotations

import asyncio
import time
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from itertools import cycle

import pytest

from perf_benchmark.core.models import (
    ChatInput,
    ExecutionSequence,
    FeedPlan,
    Message,
    RequestTemplate,
    Turn,
    WorkloadView,
)
from perf_benchmark.application.preparation.workload_feed import WorkloadFeed


class InMemoryWorkloadFeed(WorkloadFeed):
    def __init__(self, units, plan, *, turns=None) -> None:
        super().__init__(plan)
        selected = units[
            plan.rank_start : None
            if plan.rank_count is None
            else plan.rank_start + plan.rank_count
        ]
        self._iterator = iter(cycle(selected) if plan.cycle else selected)
        self._turns, self._done = turns or {}, not selected

    def _next_unit(self):
        unit = next(self._iterator, None)
        self._done = unit is None
        return unit

    def _fetch_turn(self, turn_offset, ordinal):
        return self._turns[(turn_offset, ordinal)]


def _request(index: int, *, serialized_bytes: int = 32) -> ExecutionSequence:
    unit_id = f"request-{index:02d}"
    return ExecutionSequence(
        sequence_id=unit_id,
        workload_view=WorkloadView.REQUEST,
        request_projection_id=unit_id,
        turns=(Turn(unit_id, 0, RequestTemplate(
            source_request_id=f"source-{index:02d}",
            input=ChatInput(messages=(Message("user", str(index)),)),
            expected_input_tokens=1,
            max_output_tokens=1,
        )),),
        serialized_bytes=serialized_bytes,
    )


def _session_facts():
    units, turns = [], {}
    for offset, session in enumerate(("a", "b")):
        unit_id = f"conversation-{session}"
        units.append(
            ExecutionSequence(
                sequence_id=unit_id,
                workload_view=WorkloadView.SESSION,
                session_key=unit_id,
                user_key=f"user-{session}",
                turn_count=2,
                historical_started_at=datetime.fromtimestamp(10, tz=timezone.utc),
                serialized_bytes=32,
                turn_offset=offset * 2,
            )
        )
        for ordinal in range(2):
            request_id = f"{session}-{ordinal}"
            turns[(offset * 2, ordinal)] = Turn(
                turn_id=request_id,
                ordinal=ordinal,
                request=RequestTemplate(
                    source_request_id=request_id,
                    input=ChatInput(
                        messages=(Message("user", f"question-{request_id}"),)
                    ),
                    expected_input_tokens=None,
                    max_output_tokens=None,
                    historical_created_at=datetime.fromtimestamp(
                        10 + ordinal, tz=timezone.utc
                    ),
                ),
            )
    return tuple(units), turns


@pytest.mark.asyncio
async def test_feed_replays_session_window_and_fetches_ordered_turn_facts() -> None:
    units, turns = _session_facts()
    feed = InMemoryWorkloadFeed(
        units,
        FeedPlan(rank_start=1, rank_count=1, cycle=True, max_units=2, max_bytes=4096),
        turns=turns,
    )
    try:
        sessions = await feed.fetch_units_async()
        first = await feed.fetch_turn_async(sessions[0].turn_offset, 0)
        second = await feed.fetch_turn_async(sessions[0].turn_offset, 1)
    finally:
        await feed.close()

    assert [session.session_key for session in sessions] == ["conversation-b"] * 2
    assert sessions[0].unit_id == sessions[1].unit_id
    assert sessions[0].historical_started_at == datetime.fromtimestamp(10, tz=timezone.utc)
    assert [(turn.turn_id, turn.ordinal) for turn in (first, second)] == [
        ("b-0", 0),
        ("b-1", 1),
    ]
    assert [turn.request.historical_created_at for turn in (first, second)] == [
        datetime.fromtimestamp(10, tz=timezone.utc),
        datetime.fromtimestamp(11, tz=timezone.utc),
    ]


@pytest.mark.asyncio
async def test_feed_replays_one_frozen_rank_window() -> None:
    feed = InMemoryWorkloadFeed(
        tuple(_request(index) for index in range(4)),
        FeedPlan(rank_start=1, rank_count=2, cycle=True, max_units=3, max_bytes=4096),
    )
    try:
        units = await feed.fetch_units_async(99, 99_999)
        exhausted = feed.exhausted()
    finally:
        await feed.close()

    assert [unit.unit_id for unit in units] == ["request-01", "request-02", "request-01"]
    assert exhausted is False
    with pytest.raises(RuntimeError, match="closed"):
        await feed.fetch_units_async(1, 1)


@pytest.mark.asyncio
async def test_feed_exhaustion_matches_after_exact_and_empty_windows() -> None:
    source = (_request(0), _request(1))
    feed = InMemoryWorkloadFeed(source, FeedPlan(rank_count=2, max_units=2, max_bytes=4096))
    try:
        assert len(await feed.fetch_units_async()) == 2
        assert feed.exhausted() is False
        assert await feed.fetch_units_async() == []
        assert feed.exhausted() is True
    finally:
        await feed.close()

    empty = InMemoryWorkloadFeed(source, FeedPlan(rank_count=0, cycle=True))
    try:
        assert empty.exhausted() is True
        assert await empty.fetch_units_async() == []
    finally:
        await empty.close()


@pytest.mark.asyncio
async def test_feed_enforces_count_mb_and_body_free_oversize_diagnostics() -> None:
    source = tuple(_request(index) for index in range(3))
    feed = InMemoryWorkloadFeed(source, FeedPlan(max_units=2, max_bytes=4096))
    try:
        units = await feed.fetch_units_async(99, 99_999)
        diagnostics = feed.diagnostics
    finally:
        await feed.close()

    assert len(units) == diagnostics.prefetch_units_high_water == 2
    assert 0 < diagnostics.prefetch_mb_high_water <= 4096 / (1024 * 1024)
    assert diagnostics.feeder_wait_s > 0
    with pytest.raises(FrozenInstanceError):
        diagnostics.prefetch_units_high_water = 99

    oversize = InMemoryWorkloadFeed(source, FeedPlan(max_units=1, max_bytes=1))
    try:
        with pytest.raises(MemoryError) as captured:
            await oversize.fetch_units_async()
    finally:
        await oversize.close()
    message = str(captured.value)
    assert "unit_id='request-00'" in message
    assert "observed_mb=" in message and "configured_mb=" in message
    assert "messages" not in message and "response" not in message


@pytest.mark.asyncio
async def test_background_producer_refills_bounded_queue_while_consumer_is_idle() -> None:
    plan = FeedPlan(max_units=3, max_bytes=4096)
    feed = InMemoryWorkloadFeed(tuple(_request(index) for index in range(8)), plan)
    try:
        first = await feed.fetch_units_async(1, 4096)
        for _ in range(100):
            if feed.diagnostics.queue_units == 3:
                break
            await asyncio.sleep(0)
        diagnostics = feed.diagnostics
    finally:
        await feed.close()

    assert len(first) == 1
    assert diagnostics.queue_units == diagnostics.prefetch_units_high_water == 3
    assert 0 < diagnostics.queue_bytes <= plan.max_bytes
    assert diagnostics.producer_rows_per_s > 0
    assert diagnostics.consumer_rows_per_s > 0


@pytest.mark.asyncio
async def test_prime_accepts_effective_byte_watermark_when_next_unit_does_not_fit() -> None:
    feed = InMemoryWorkloadFeed(
        (_request(0, serialized_bytes=6), _request(1, serialized_bytes=6)),
        FeedPlan(max_units=2, max_bytes=10),
    )
    try:
        await asyncio.wait_for(feed.prime(), timeout=0.2)
        diagnostics = feed.diagnostics
    finally:
        await feed.close()

    assert diagnostics.queue_units == 1
    assert diagnostics.queue_bytes == 6


@pytest.mark.asyncio
async def test_qualified_feed_raises_immediately_when_runtime_queue_starves() -> None:
    class SlowFeed(InMemoryWorkloadFeed):
        def _next_unit(self):
            time.sleep(0.02)
            return super()._next_unit()

    feed = SlowFeed(tuple(_request(index) for index in range(2)), FeedPlan(max_units=1))
    try:
        await feed.prime()
        feed.enforce_no_starvation()
        assert len(await feed.fetch_units_async()) == 1
        with pytest.raises(RuntimeError, match="Input Starvation"):
            await feed.fetch_units_async()
    finally:
        await feed.close()

    assert feed.diagnostics.feed_starvation_count == 1
