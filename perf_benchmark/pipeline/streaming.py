from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass
import json
import sys
from contextlib import AsyncExitStack
from typing import cast

import pyarrow as pa

from perf_benchmark.core.models import (
    ContextMode,
    InputKind,
    Metadata,
    Run,
    Session,
    Trial,
    Turn,
)
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.pipeline.payloads import BlobStore, PayloadRef
from perf_benchmark.pipeline.resources import own

ArrowBatchStream = AsyncIterator[pa.RecordBatch]

NORMALIZED_SCHEMA = pa.schema(
    [
        pa.field("source_order", pa.int64(), nullable=False),
        pa.field("session_id", pa.string(), nullable=False),
        pa.field("turn_id", pa.string(), nullable=False),
        pa.field("turn_order_key", pa.int64(), nullable=False),
        pa.field("input_kind", pa.string(), nullable=False),
        pa.field("context_mode", pa.string(), nullable=False),
        pa.field("request_payload_offset", pa.int64(), nullable=False),
        pa.field("request_payload_bytes", pa.int64(), nullable=False),
        pa.field("recorded_response_payload_offset", pa.int64()),
        pa.field("recorded_response_payload_bytes", pa.int64()),
        pa.field("estimated_input_tokens", pa.int32(), nullable=False),
        pa.field("reference_output_tokens", pa.int32()),
        pa.field("requested_output_tokens", pa.int32()),
        pa.field("created_at", pa.timestamp("us", tz="UTC")),
        pa.field("metadata_json", pa.string(), nullable=False),
    ]
)

SELECTED_SCHEMA = pa.schema(
    [
        pa.field("source_order", pa.int64(), nullable=False),
        pa.field("session_ordinal", pa.int32(), nullable=False),
        pa.field("session_id", pa.string(), nullable=False),
        pa.field("turn_id", pa.string(), nullable=False),
        pa.field("turn_order_key", pa.int64(), nullable=False),
        pa.field("turn_ordinal", pa.int32(), nullable=False),
        pa.field("input_kind", pa.string(), nullable=False),
        pa.field("context_mode", pa.string(), nullable=False),
        pa.field("request_payload_offset", pa.int64(), nullable=False),
        pa.field("request_payload_bytes", pa.int64(), nullable=False),
        pa.field("recorded_response_payload_offset", pa.int64()),
        pa.field("recorded_response_payload_bytes", pa.int64()),
        pa.field("estimated_input_tokens", pa.int32(), nullable=False),
        pa.field("reference_output_tokens", pa.int32()),
        pa.field("requested_output_tokens", pa.int32()),
        pa.field("created_at", pa.timestamp("us", tz="UTC")),
        pa.field("metadata_json", pa.string(), nullable=False),
    ]
)


@dataclass(frozen=True, slots=True)
class _TurnPlan:
    ordinal: int
    input_kind: InputKind
    context_mode: ContextMode
    request_payload_ref: PayloadRef
    recorded_response_payload_ref: PayloadRef | None
    estimated_input_tokens: int
    reference_output_tokens: int | None
    requested_output_tokens: int | None
    metadata: Metadata


@dataclass(frozen=True, slots=True)
class _SessionPlan:
    ordinal: int
    source_session_id: str
    turns: tuple[_TurnPlan, ...]


def _decode_session_plans(
    batches: tuple[pa.RecordBatch, ...],
) -> tuple[_SessionPlan, ...]:
    current_source_id: str | None = None
    current_session_ordinal: int | None = None
    turns: list[_TurnPlan] = []
    sessions: list[_SessionPlan] = []
    seen: set[str] = set()

    def append_session(source_id: str, ordinal: int) -> None:
        if not turns:
            raise ValueError(f"session has no Turns: {source_id}")
        metadata_source_id = turns[0].metadata.get("source_session_id", source_id)
        sessions.append(
            _SessionPlan(
                ordinal=ordinal,
                source_session_id=str(metadata_source_id),
                turns=tuple(turns),
            )
        )

    for batch in batches:
        if not batch.schema.equals(SELECTED_SCHEMA):
            raise TypeError("selection does not match selected Arrow schema")
        for row in batch.to_pylist():
            source_session_id = str(row["session_id"])
            session_ordinal = int(row["session_ordinal"])
            if current_source_id is not None and source_session_id != current_source_id:
                seen.add(current_source_id)
                if source_session_id in seen:
                    raise ValueError(f"session_id is not contiguous: {source_session_id}")
                assert current_session_ordinal is not None
                append_session(current_source_id, current_session_ordinal)
                turns = []
            if source_session_id != current_source_id:
                if session_ordinal != len(seen):
                    raise ValueError("session ordinal is not contiguous")
                current_source_id = source_session_id
                current_session_ordinal = session_ordinal
            elif session_ordinal != current_session_ordinal:
                raise ValueError("session ordinal changed within Session")

            ordinal = int(row["turn_ordinal"])
            if ordinal != len(turns):
                raise ValueError(f"turn ordinal is not contiguous in session {source_session_id}")
            metadata = json.loads(row["metadata_json"])
            if not isinstance(metadata, dict):
                raise TypeError("canonical metadata must decode to an object")
            input_kind = row["input_kind"]
            if not isinstance(input_kind, str) or not input_kind:
                raise ValueError(f"empty canonical input_kind: {input_kind}")
            context_mode = str(row["context_mode"])
            if context_mode not in {"snapshot", "recorded", "live"}:
                raise ValueError(f"unsupported canonical context_mode: {context_mode}")
            response_offset = row["recorded_response_payload_offset"]
            response_bytes = row["recorded_response_payload_bytes"]
            if (response_offset is None) != (response_bytes is None):
                raise ValueError("recorded response payload ref is incomplete")
            if context_mode == "recorded" and response_offset is None:
                raise ValueError("recorded Turn requires an assistant response payload")
            source_turn_id = str(row["turn_id"])
            turns.append(
                _TurnPlan(
                    ordinal=ordinal,
                    input_kind=cast(InputKind, input_kind),
                    context_mode=cast(ContextMode, context_mode),
                    request_payload_ref=PayloadRef(
                        int(row["request_payload_offset"]),
                        int(row["request_payload_bytes"]),
                    ),
                    recorded_response_payload_ref=(
                        PayloadRef(int(response_offset), int(response_bytes))
                        if response_offset is not None
                        else None
                    ),
                    estimated_input_tokens=int(row["estimated_input_tokens"]),
                    reference_output_tokens=(
                        int(row["reference_output_tokens"])
                        if row["reference_output_tokens"] is not None
                        else None
                    ),
                    metadata={
                        "source_session_id": source_session_id,
                        "source_turn_id": source_turn_id,
                        **metadata,
                    },
                    requested_output_tokens=row["requested_output_tokens"],
                )
            )
    if current_source_id is not None:
        assert current_session_ordinal is not None
        append_session(current_source_id, current_session_ordinal)
    return tuple(sessions)


def _materialize_sessions(
    plans: tuple[_SessionPlan, ...],
    trial: Trial,
) -> tuple[Session, ...]:
    sessions: list[Session] = []
    for plan in plans:
        turns = [
            Turn(
                id=f"{trial.id}:turn-{plan.ordinal}-{turn.ordinal}",
                ordinal=turn.ordinal,
                input_kind=turn.input_kind,
                context_mode=turn.context_mode,
                request_payload_ref=turn.request_payload_ref,
                recorded_response_payload_ref=turn.recorded_response_payload_ref,
                estimated_input_tokens=turn.estimated_input_tokens,
                reference_output_tokens=turn.reference_output_tokens,
                requested_output_tokens=turn.requested_output_tokens,
                metadata=deepcopy(turn.metadata),
            )
            for turn in plan.turns
        ]
        session = Session(
            id=f"{trial.id}:session-{plan.ordinal}",
            trial_id=trial.id,
            ordinal=plan.ordinal,
            turns=turns,
            metadata={"source_session_id": plan.source_session_id},
        )
        session.link()
        sessions.append(session)
    return tuple(sessions)


class _PreparedSessionStream:
    def __init__(
        self,
        source: Iterator[Session],
        prepare_session: Callable[[Session], Awaitable[bool]],
        capacity: int,
    ) -> None:
        self._source = source
        self._prepare_session = prepare_session
        self._capacity = capacity
        self._primed: deque[Session] = deque()
        self._done = False
        self._closed = False

    @classmethod
    async def open(
        cls,
        source: Iterator[Session],
        prepare_session: Callable[[Session], Awaitable[bool]],
        capacity: int,
    ) -> _PreparedSessionStream:
        stream = cls(source, prepare_session, capacity)
        try:
            await stream._prime()
        except BaseException:
            await stream.aclose()
            raise
        return stream

    async def _prime(self) -> None:
        while len(self._primed) < self._capacity:
            try:
                session = next(self._source)
            except StopIteration:
                self._done = True
                break
            if not await self._prepare_session(session):
                self._done = True
                break
            self._primed.append(session)

    def __aiter__(self) -> _PreparedSessionStream:
        return self

    async def __anext__(self) -> Session:
        if self._primed:
            return self._primed.popleft()
        if self._done:
            raise StopAsyncIteration
        try:
            session = next(self._source)
        except StopIteration:
            self._done = True
            raise StopAsyncIteration from None
        if not await self._prepare_session(session):
            self._done = True
            raise StopAsyncIteration
        return session

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._primed.clear()
        self._source = iter(())


class PreparedCorpus:
    def __init__(
        self,
        payloads: BlobStore,
        plans: tuple[_SessionPlan, ...] = (),
    ) -> None:
        self.payloads = payloads
        self.plans = plans

    async def prepare(
        self,
        run: Run,
        ctx: RunContext,
        lifecycle,
        loader,
        normalizer,
        selector,
    ) -> None:
        resources = AsyncExitStack()
        normalized_batches: list[pa.RecordBatch] = []
        selected_batches: list[pa.RecordBatch] = []
        try:
            await lifecycle.start("loader")
            source = await loader.open(run, ctx.stage("loader"))
            own(resources, source.close)
            await lifecycle.start("normalization")
            normalized = normalizer.transform(source, run, ctx.stage("normalization"))
            own(resources, normalized.aclose)
            async for batch in normalized:
                if not batch.schema.equals(NORMALIZED_SCHEMA):
                    raise TypeError("normalization output does not match normalized schema")
                normalized_batches.append(batch)
                if ctx.cancellation.is_cancelled():
                    break

            await lifecycle.start("selector")

            async def normalized_source():
                for batch in normalized_batches:
                    yield batch

            selected = selector.select(normalized_source(), run, ctx.stage("selector"))
            own(resources, selected.aclose)
            if not ctx.cancellation.is_cancelled():
                async for batch in selected:
                    if not batch.schema.equals(SELECTED_SCHEMA):
                        raise TypeError("selector output does not match selected schema")
                    selected_batches.append(batch)
                    if ctx.cancellation.is_cancelled():
                        break
            ctx.payloads.seal()
            normalized_batches.clear()
            plans: tuple[_SessionPlan, ...] = ()
            if ctx.cancellation.is_cancelled():
                await lifecycle.cancel_open()
            else:
                if not selected_batches:
                    raise ValueError("selector produced no records")
                plans = await asyncio.to_thread(
                    _decode_session_plans,
                    tuple(selected_batches),
                )
                if not plans:
                    raise ValueError("selector produced no records")
                selected_batches.clear()
                await lifecycle.complete_open()
            self.plans = plans
        except BaseException as exc:
            await lifecycle.fail_open(exc, stages=("loader", "normalization", "selector"))
            raise
        finally:
            await resources.__aexit__(*sys.exc_info())

    def payload(self, ref: PayloadRef) -> memoryview:
        return self.payloads.view(ref)

    def materialize_sessions(self, trial: Trial) -> tuple[Session, ...]:
        return _materialize_sessions(self.plans, trial)

    async def close(self) -> None:
        self.plans = ()
        self.payloads.close()


__all__ = [
    "ArrowBatchStream",
    "NORMALIZED_SCHEMA",
    "PreparedCorpus",
    "SELECTED_SCHEMA",
    "_PreparedSessionStream",
]
