from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone

import pytest

from perf_benchmark.config import EffectiveConfig, LegacyClientLanesConfig
from perf_benchmark.core.models import (
    ChatInput,
    ConversationTraceRef,
    Message,
    RequestTemplate,
    Turn,
)
from perf_benchmark.core.runtime import RequestOutcome, RequestResult
from perf_benchmark.engine.events import EventPublisher
from perf_benchmark.engine.legacy_lanes import LegacyClientLanesController
from perf_benchmark.engine.load_engine import LoadEngine
from perf_benchmark.engine.session import AppendActualOutputPolicy


class FakeClock:
    def __init__(self) -> None:
        self.now = 0

    def monotonic_ns(self) -> int:
        return self.now

    async def sleep_until(self, due_ns: int) -> None:
        self.now = max(self.now, due_ns)
        await asyncio.sleep(0)


class ConversationCursor:
    def __init__(self, conversations: int, turns: int) -> None:
        self.units = []
        self.turns = {}
        for conversation in range(conversations):
            unit_id = f"conversation-{conversation}"
            self.units.append(
                ConversationTraceRef(
                    unit_id=unit_id,
                    session_key=unit_id,
                    user_key=f"user-{conversation}",
                    turn_count=turns,
                    historical_started_at=datetime.now(timezone.utc),
                )
            )
            for ordinal in range(turns):
                self.turns[(unit_id, ordinal)] = Turn(
                    turn_id=f"{unit_id}-turn-{ordinal}",
                    ordinal=ordinal,
                    request=RequestTemplate(
                        source_request_id=f"{unit_id}-request-{ordinal}",
                        input=ChatInput(
                            messages=(Message("user", f"question-{conversation}-{ordinal}"),)
                        ),
                        expected_input_tokens=1,
                        max_output_tokens=1,
                    ),
                )
        self.position = 0

    async def fetch_units_async(self, max_units: int, _max_bytes: int):
        result = self.units[self.position : self.position + max_units]
        self.position += len(result)
        return result

    async def fetch_turn_async(self, unit_id: str, ordinal: int):
        return self.turns[(unit_id, ordinal)]

    def exhausted(self) -> bool:
        return self.position == len(self.units)


class TimedClient:
    def __init__(self, clock: FakeClock, latency_ns: int = 100_000_000) -> None:
        self.clock = clock
        self.latency_ns = latency_ns
        self.calls: list[tuple[int, str, tuple[tuple[str, str], ...]]] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def execute(self, spec, _observer):
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        self.calls.append(
            (
                self.clock.now,
                spec.turn_id,
                tuple((message.role, message.content) for message in spec.input.messages),
            )
        )
        await asyncio.sleep(0)
        started = self.clock.now
        self.clock.now += self.latency_ns
        self.in_flight -= 1
        return RequestResult(
            spec=spec,
            outcome=RequestOutcome.SUCCESS,
            scheduled_offset_ns=started,
            started_offset_ns=started,
            first_output_offset_ns=started + 1,
            completed_offset_ns=self.clock.now,
            completion_tokens=1,
            generated_text=f"answer-{spec.turn_id}",
        )


def _engine(client, clock) -> LoadEngine:
    ids = iter(f"id-{index}" for index in range(1000))
    return LoadEngine(
        client,
        EventPublisher(lambda _event: None, id_factory=lambda: next(ids)),
        id_factory=lambda: next(ids),
        clock=clock,
    )


@pytest.mark.asyncio
async def test_single_legacy_lane_round_robins_and_paces_after_completion() -> None:
    clock = FakeClock()
    client = TimedClient(clock)
    seed = 11
    result = await _engine(client, clock).run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(conversations=2, turns=2),
        controller=LegacyClientLanesController(
            clients=1,
            per_client_request_rate=2,
            max_active_sessions_per_client=2,
            conversation_sampling="round-robin",
            seed=seed,
            context=AppendActualOutputPolicy(),
        ),
    )

    assert [call[1] for call in client.calls] == [
        "conversation-0-turn-0",
        "conversation-1-turn-0",
        "conversation-0-turn-1",
        "conversation-1-turn-1",
    ]
    rng = random.Random(seed)
    delays = [int(rng.expovariate(2) * 1e9) for _ in range(3)]
    expected = [0]
    for delay in delays:
        expected.append(expected[-1] + client.latency_ns + delay)
    assert [call[0] for call in client.calls] == expected
    assert client.calls[2][2] == (
        ("user", "question-0-0"),
        ("assistant", "answer-conversation-0-turn-0"),
        ("user", "question-0-1"),
    )
    assert result.sessions_completed == 2


@pytest.mark.asyncio
async def test_legacy_lanes_bound_global_in_flight_by_client_count() -> None:
    clock = FakeClock()
    client = TimedClient(clock, latency_ns=0)
    result = await _engine(client, clock).run(
        run_id="run",
        trial_id="trial",
        cursor=ConversationCursor(conversations=6, turns=1),
        controller=LegacyClientLanesController(
            clients=3,
            per_client_request_rate=float("inf"),
            max_active_sessions_per_client=1,
            conversation_sampling="random",
            seed=7,
            context=AppendActualOutputPolicy(),
        ),
    )

    assert result.total == result.succeeded == 6
    assert result.max_in_flight == client.max_in_flight == 3


def test_legacy_lane_workload_is_typed_and_requires_conversation_data(
    tmp_path,
) -> None:
    workload = LegacyClientLanesConfig(
        clients=2,
        per_client_request_rate=1.5,
        max_active_sessions_per_client=3,
        conversation_sampling="round-robin",
    )

    assert workload.kind == "legacy-client-lanes"
    assert workload.clients == 2
    with pytest.raises(ValueError, match="conversation"):
        EffectiveConfig.model_validate(
            {
                "target": {"base_url": "http://localhost", "model": "m"},
                "dataset": {
                    "path": str(tmp_path / "data.jsonl"),
                    "work_dir": str(tmp_path / "work"),
                    "builder": "independent",
                },
                "workload": workload.model_dump(),
                "output": {"result_db": str(tmp_path / "results.db")},
            }
        )
