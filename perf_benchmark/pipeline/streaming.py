from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import AsyncExitStack
from copy import deepcopy
from dataclasses import dataclass, replace
import json
import sys
from pathlib import Path
from types import MappingProxyType
from typing import Protocol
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
    require_metadata,
)
from perf_benchmark.core.lifecycle import (
    NORMALIZATION_BATCH_COMPLETED,
    NORMALIZATION_RECORD_FAILED,
    SELECTOR_BATCH_COMPLETED,
)
from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.pipeline.context import (
    NormalizationContext,
    RunContext,
    SelectorContext,
)
from perf_benchmark.pipeline.contracts.loader import (
    DatasetSource,
    LoaderPlugin,
    SOURCE_ORDER_COLUMN,
)
from perf_benchmark.pipeline.contracts.normalization import (
    NORMALIZED_SCHEMA,
    NormalizationPlugin,
    RecordNormalizationError,
    TokenTexts,
    TurnDraft,
    resolve_token,
    token_plan,
)
from perf_benchmark.pipeline.contracts.selector import (
    SELECTED_SCHEMA,
    SelectionResult,
    SelectorPlugin,
)
from perf_benchmark.pipeline.datasets import LoaderHost
from perf_benchmark.pipeline.payloads import BlobStore, PayloadRef
from perf_benchmark.pipeline.resources import own

ArrowBatchStream = AsyncIterator[pa.RecordBatch]

class _EventSink(Protocol):
    async def emit(self, name: str, **values: object) -> None: ...


class _TokenizerState:
    def __init__(self, path: str | None, base_dir: Path) -> None:
        self._path = path
        self._base_dir = base_dir
        self._tokenizer: ModelTokenizer | None = None

    def encode(self, values: list[str]) -> list[int]:
        tokenizer = self._tokenizer
        if tokenizer is None:
            tokenizer = self._tokenizer = ModelTokenizer(
                self._path,
                base_dir=self._base_dir,
            )
        return tokenizer.count_batch(values)


class NormalizationHost:
    def __init__(
        self,
        plugin: NormalizationPlugin,
        *,
        run_id: str,
        payloads: BlobStore,
        events: _EventSink,
    ) -> None:
        self._plugin = plugin
        self._run_id = run_id
        self._payloads = payloads
        self._events = events

    def transform(
        self,
        source: DatasetSource,
        ctx: NormalizationContext,
    ) -> ArrowBatchStream:
        async def generate() -> AsyncIterator[pa.RecordBatch]:
            tokenizer = _TokenizerState(self._plugin.tokenizer_path, ctx.base_dir)
            async for batch in source.batches():
                if ctx.cancellation.is_cancelled():
                    break
                try:
                    rows = await asyncio.to_thread(
                        _prepare_normalized_batch,
                        self._plugin,
                        batch,
                        tokenizer,
                        self._payloads,
                        self._run_id,
                    )
                except RecordNormalizationError as exc:
                    await self._events.emit(
                        NORMALIZATION_RECORD_FAILED,
                        stage="normalization",
                        data={
                            "source_order": exc.source_order,
                            "error": f"{type(exc.error).__name__}: {exc.error}",
                        },
                    )
                    raise exc.error
                if not rows:
                    continue
                output = pa.RecordBatch.from_pylist(rows, schema=NORMALIZED_SCHEMA)
                await self._events.emit(
                    NORMALIZATION_BATCH_COMPLETED,
                    stage="normalization",
                    data={"rows": output.num_rows, "metadata_bytes": output.nbytes},
                )
                yield output

        return generate()


def _prepare_normalized_batch(
    plugin: NormalizationPlugin,
    batch: pa.RecordBatch,
    tokenizer: _TokenizerState,
    payloads: BlobStore,
    run_id: str,
) -> list[dict[str, object]]:
    if SOURCE_ORDER_COLUMN not in batch.schema.names:
        raise TypeError(f"loader output is missing {SOURCE_ORDER_COLUMN}")
    order_column = batch.column(SOURCE_ORDER_COLUMN)
    if not order_column.type.equals(pa.int64()) or order_column.null_count:
        raise TypeError("loader source order must be non-null int64")
    source_orders = set(order_column.to_pylist())
    drafts = list(plugin.normalize_batch(batch))
    prepared: list[TurnDraft] = []
    for draft in drafts:
        source_order = draft.source_order
        try:
            _validate_turn_draft(draft, source_orders)
            prepared.append(draft)
        except BaseException as exc:
            if source_order is None:
                raise
            raise RecordNormalizationError(source_order, exc) from exc
    resolved = _resolve_draft_tokens(prepared, tokenizer)
    rows: list[dict[str, object]] = []
    for draft in resolved:
        assert draft.source_order is not None
        try:
            rows.append(_normalized_row(draft, run_id, payloads))
        except BaseException as exc:
            raise RecordNormalizationError(draft.source_order, exc) from exc
    return rows


def _validate_turn_draft(draft: TurnDraft, source_orders: set[int]) -> None:
    if not isinstance(draft, TurnDraft):
        raise TypeError("normalization plugin must yield TurnDraft values")
    if isinstance(draft.source_order, bool) or not isinstance(draft.source_order, int):
        raise TypeError("TurnDraft source_order must be an integer")
    if draft.source_order < 0:
        raise ValueError("TurnDraft source_order must be non-negative")
    if draft.source_order not in source_orders:
        raise ValueError("TurnDraft source_order does not belong to the source batch")
    for name, value in (("session_id", draft.session_id), ("turn_id", draft.turn_id)):
        if not isinstance(value, str) or not value:
            raise ValueError(f"TurnDraft {name} must be non-empty text")
    if draft.source_session_id is not None and (
        not isinstance(draft.source_session_id, str) or not draft.source_session_id
    ):
        raise ValueError("TurnDraft source_session_id must be non-empty text")
    if isinstance(draft.turn_order_key, bool) or not isinstance(draft.turn_order_key, int):
        raise TypeError("turn_order_key must be an integer")
    if draft.turn_order_key < 0:
        raise ValueError("turn_order_key must be non-negative")
    if not isinstance(draft.input_kind, str) or not draft.input_kind:
        raise ValueError("input_kind must be non-empty text")
    if draft.context_mode not in {"snapshot", "recorded", "live"}:
        raise ValueError(f"unsupported context_mode: {draft.context_mode}")
    if draft.context_mode == "recorded" and draft.recorded_response is None:
        raise ValueError("recorded context requires a recorded assistant response")
    if draft.created_at is not None and draft.created_at.tzinfo is None:
        raise ValueError("created_at must include a timezone")
    require_metadata(draft.metadata, event="normalization TurnDraft")
    reserved = {"source_order", "source_session_id", "source_turn_id"}.intersection(
        draft.metadata
    )
    if reserved:
        raise ValueError(
            "TurnDraft metadata uses reserved keys: " + ", ".join(sorted(reserved))
        )
    requested = draft.requested_output_tokens
    if requested is not None:
        if isinstance(requested, bool) or not isinstance(requested, int):
            raise TypeError("requested_output_tokens must be a positive integer")
        if requested <= 0:
            raise ValueError("requested_output_tokens must be positive")


def _resolve_draft_tokens(
    drafts: list[TurnDraft],
    tokenizer: _TokenizerState,
) -> list[TurnDraft]:
    texts: list[str] = []
    plans: list[tuple[int | TokenTexts, int | TokenTexts | None]] = []
    for draft in drafts:
        input_plan = token_plan(draft.estimated_input_tokens, "input token count")
        output_plan = (
            token_plan(draft.reference_output_tokens, "output token count")
            if draft.reference_output_tokens is not None
            else None
        )
        plans.append((input_plan, output_plan))
        for plan in (input_plan, output_plan):
            if isinstance(plan, TokenTexts):
                texts.extend(plan.texts)
    lengths: Iterator[int] = iter(tokenizer.encode(texts) if texts else ())
    return [
        replace(
            draft,
            estimated_input_tokens=resolve_token(input_plan, lengths),
            reference_output_tokens=(
                resolve_token(output_plan, lengths) if output_plan is not None else None
            ),
        )
        for draft, (input_plan, output_plan) in zip(drafts, plans, strict=True)
    ]


def _normalized_row(
    draft: TurnDraft,
    run_id: str,
    payloads: BlobStore,
) -> dict[str, object]:
    request_ref = payloads.append(_json_bytes(draft.request))
    response_ref = (
        payloads.append(_json_bytes(draft.recorded_response))
        if draft.recorded_response is not None
        else None
    )
    assert draft.source_order is not None
    metadata = {
        "source_order": draft.source_order,
        "source_session_id": draft.source_session_id or draft.session_id,
        "source_turn_id": draft.turn_id,
        **draft.metadata,
    }
    return {
        "source_order": draft.source_order,
        "session_id": f"{run_id}:{draft.session_id}",
        "turn_id": f"{run_id}:{draft.turn_id}",
        "turn_order_key": draft.turn_order_key,
        "input_kind": draft.input_kind,
        "context_mode": draft.context_mode,
        "request_payload_offset": request_ref.offset,
        "request_payload_bytes": request_ref.byte_length,
        "recorded_response_payload_offset": response_ref.offset if response_ref else None,
        "recorded_response_payload_bytes": response_ref.byte_length if response_ref else None,
        "estimated_input_tokens": draft.estimated_input_tokens,
        "reference_output_tokens": draft.reference_output_tokens,
        "requested_output_tokens": draft.requested_output_tokens,
        "created_at": draft.created_at,
        "metadata_json": json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
    }


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


@dataclass(frozen=True, slots=True)
class SelectedDataset:
    batches: tuple[pa.RecordBatch, ...]
    counts: Mapping[str, int]


class SelectorHost:
    def __init__(self, plugin: SelectorPlugin, *, events: _EventSink) -> None:
        self._plugin = plugin
        self._events = events

    async def select(
        self,
        source: ArrowBatchStream,
        ctx: SelectorContext,
    ) -> SelectedDataset:
        batches: list[pa.RecordBatch] = []
        async for batch in source:
            if not batch.schema.equals(NORMALIZED_SCHEMA):
                raise TypeError("normalization output does not match normalized schema")
            batches.append(batch)
            if ctx.cancellation.is_cancelled():
                return SelectedDataset((), MappingProxyType({}))
        table = pa.Table.from_batches(batches, schema=NORMALIZED_SCHEMA)
        batches.clear()
        selected = await asyncio.to_thread(_select_table, self._plugin, table)
        for index, batch in enumerate(selected.batches):
            await self._events.emit(
                SELECTOR_BATCH_COMPLETED,
                stage="selector",
                data={"batch_index": index, "rows": batch.num_rows},
            )
        return selected


def _select_table(plugin: SelectorPlugin, table: pa.Table) -> SelectedDataset:
    if table.num_rows == 0:
        raise ValueError("selector received no normalized records")
    sessions = _validate_source_turns(table)
    result = plugin.select(table)
    if not isinstance(result, SelectionResult):
        raise TypeError("selector plugin must return SelectionResult")
    indices = result.indices
    if not isinstance(indices, pa.Array) or not indices.type.equals(pa.int64()):
        raise TypeError("SelectionResult indices must be an int64 Arrow array")
    if indices.null_count:
        raise ValueError("SelectionResult indices cannot contain nulls")
    values = indices.to_pylist()
    if not values:
        raise ValueError("selector produced no records")
    if len(values) != len(set(values)):
        raise ValueError("SelectionResult indices must be unique")
    if min(values) < 0 or max(values) >= table.num_rows:
        raise ValueError("SelectionResult index is outside normalized input")
    selected = table.take(indices)
    session_ordinals, turn_ordinals = _selection_ordinals(selected, sessions)
    selected = selected.append_column(
        "session_ordinal", pa.array(session_ordinals, type=pa.int32())
    ).append_column("turn_ordinal", pa.array(turn_ordinals, type=pa.int32()))
    selected = selected.select(SELECTED_SCHEMA.names).cast(SELECTED_SCHEMA)
    diagnostics = _validate_diagnostics(result.diagnostics)
    selected_sessions = len(set(selected.column("session_id").to_pylist()))
    counts = MappingProxyType(
        {
            "candidates": len(sessions),
            "selected": selected_sessions,
            "selected_turns": selected.num_rows,
            **diagnostics,
        }
    )
    return SelectedDataset(
        tuple(selected.to_batches(max_chunksize=65_536)),
        counts,
    )


def _validate_source_turns(table: pa.Table) -> dict[str, tuple[int, ...]]:
    sessions: dict[str, list[int]] = {}
    seen: set[tuple[str, int]] = set()
    for session_id, order_key in zip(
        table.column("session_id").to_pylist(),
        table.column("turn_order_key").to_pylist(),
        strict=True,
    ):
        key = (str(session_id), int(order_key))
        if key in seen:
            raise ValueError(f"session has ambiguous turn_order_key: {session_id}")
        seen.add(key)
        sessions.setdefault(key[0], []).append(key[1])
    return {name: tuple(sorted(values)) for name, values in sessions.items()}


def _selection_ordinals(
    table: pa.Table,
    source_sessions: Mapping[str, tuple[int, ...]],
) -> tuple[list[int], list[int]]:
    session_ordinals: list[int] = []
    turn_ordinals: list[int] = []
    seen: set[str] = set()
    current: str | None = None
    selected_keys: list[int] = []

    def finish(session_id: str) -> None:
        expected = source_sessions[session_id][: len(selected_keys)]
        if tuple(selected_keys) != expected:
            raise ValueError(f"selected Turns are not a Session prefix: {session_id}")

    for session_value, key_value in zip(
        table.column("session_id").to_pylist(),
        table.column("turn_order_key").to_pylist(),
        strict=True,
    ):
        session_id = str(session_value)
        if session_id != current:
            if current is not None:
                finish(current)
                seen.add(current)
            if session_id in seen:
                raise ValueError(f"selected session_id is not contiguous: {session_id}")
            current = session_id
            selected_keys = []
        selected_keys.append(int(key_value))
        session_ordinals.append(len(seen))
        turn_ordinals.append(len(selected_keys) - 1)
    assert current is not None
    finish(current)
    return session_ordinals, turn_ordinals


def _validate_diagnostics(values: Mapping[str, int]) -> dict[str, int]:
    if not isinstance(values, Mapping):
        raise TypeError("SelectionResult diagnostics must be a mapping")
    reserved = {"candidates", "selected", "selected_turns"}
    diagnostics: dict[str, int] = {}
    for name, value in values.items():
        if not isinstance(name, str) or not name:
            raise TypeError("selector diagnostic names must be non-empty text")
        if name in reserved:
            raise ValueError(f"selector diagnostic is reserved: {name}")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise TypeError(f"selector diagnostic {name} must be a non-negative integer")
        diagnostics[name] = value
    return diagnostics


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


def _materialize_session(
    plan: _SessionPlan,
    trial: Trial,
    ordinal: int,
    *,
    cycle: int | None = None,
) -> Session:
    turns = [
            Turn(
                id=f"{trial.id}:turn-{ordinal}-{turn.ordinal}",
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
    metadata = {"source_session_id": plan.source_session_id}
    if cycle is not None:
        metadata.update(cycle=cycle, source_session_ordinal=plan.ordinal)
    session = Session(
        id=f"{trial.id}:session-{ordinal}", trial_id=trial.id, ordinal=ordinal,
        turns=turns, metadata=metadata,
    )
    session.link()
    return session


class DatasetExhausted(RuntimeError):
    pass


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
    ) -> None:
        resources = AsyncExitStack()
        normalized_batches: list[pa.RecordBatch] = []
        try:
            loader_plugin = ctx.binding("loader").plugin
            normalization_plugin = ctx.binding("normalization").plugin
            selector_plugin = ctx.binding("selector").plugin
            if not isinstance(loader_plugin, LoaderPlugin):
                raise TypeError("bound loader does not implement LoaderPlugin")
            if not isinstance(normalization_plugin, NormalizationPlugin):
                raise TypeError("bound normalization does not implement NormalizationPlugin")
            if not isinstance(selector_plugin, SelectorPlugin):
                raise TypeError("bound selector does not implement SelectorPlugin")
            loader = LoaderHost(loader_plugin, events=ctx.events)
            normalizer = NormalizationHost(
                normalization_plugin,
                run_id=run.id,
                payloads=ctx.payloads,
                events=ctx.events,
            )
            selector = SelectorHost(selector_plugin, events=ctx.events)
            await lifecycle.start("loader")
            source = await loader.open(ctx.loader_context())
            own(resources, source.close)
            await lifecycle.start("normalization")
            normalized = normalizer.transform(source, ctx.normalization_context())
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

            selected = SelectedDataset((), MappingProxyType({}))
            if not ctx.cancellation.is_cancelled():
                selected = await selector.select(
                    normalized_source(),
                    ctx.selector_context(),
                )
                run.counts.update(selected.counts)
            ctx.payloads.seal()
            normalized_batches.clear()
            plans: tuple[_SessionPlan, ...] = ()
            if ctx.cancellation.is_cancelled():
                await lifecycle.cancel_open()
            else:
                if not selected.batches:
                    raise ValueError("selector produced no records")
                plans = await asyncio.to_thread(
                    _decode_session_plans,
                    selected.batches,
                )
                if not plans:
                    raise ValueError("selector produced no records")
                await lifecycle.complete_open()
            self.plans = plans
        except BaseException as exc:
            await lifecycle.fail_open(exc, stages=("loader", "normalization", "selector"))
            raise
        finally:
            await resources.__aexit__(*sys.exc_info())

    def payload(self, ref: PayloadRef) -> memoryview:
        return self.payloads.view(ref)

    @property
    def session_count(self) -> int:
        return len(self.plans)

    def materialize_sessions(self, trial: Trial) -> tuple[Session, ...]:
        return tuple(_materialize_session(plan, trial, index) for index, plan in enumerate(self.plans))

    def session_stream(self, trial: Trial, *, session_count: int | None, on_exhausted: str):
        if not self.plans and (session_count is None or session_count > 0):
            raise DatasetExhausted("dataset has 0 Sessions")
        if session_count is not None and on_exhausted == "error" and session_count > len(self.plans):
            raise DatasetExhausted(
                f"dataset has {len(self.plans)} Sessions but stop.session_count={session_count}"
            )
        plan_count = len(self.plans)

        async def generate():
            ordinal = 0
            while session_count is None or ordinal < session_count:
                if ordinal >= plan_count and on_exhausted == "error":
                    raise DatasetExhausted("dataset exhausted while scheduling Sessions")
                plan = self.plans[ordinal % plan_count]
                yield _materialize_session(
                    plan,
                    trial,
                    ordinal,
                    cycle=ordinal // plan_count if on_exhausted == "cycle" else None,
                )
                ordinal += 1

        return generate()

    async def close(self) -> None:
        self.plans = ()
        self.payloads.close()


__all__ = [
    "ArrowBatchStream",
    "NORMALIZED_SCHEMA",
    "PreparedCorpus",
    "SELECTED_SCHEMA",
    "DatasetExhausted",
]
