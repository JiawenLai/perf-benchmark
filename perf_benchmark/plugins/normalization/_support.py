from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from itertools import chain
from queue import Full
from typing import Any

import janus
import pyarrow as pa
from tokenizers import Tokenizer

from perf_benchmark.core.lifecycle import (
    NORMALIZATION_BATCH_COMPLETED,
    NORMALIZATION_RECORD_FAILED,
)
from perf_benchmark.core.models import ContextMode, InputKind, Metadata, Run
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.datasets import SOURCE_ORDER_COLUMN
from perf_benchmark.pipeline.payloads import CHUNK_BYTES, PayloadRef
from perf_benchmark.pipeline.streaming import CANONICAL_SCHEMA, streaming_settings
from perf_benchmark.plugins.normalization.tokenizer import load_tokenizer


@dataclass(frozen=True, slots=True)
class TokenTexts:
    texts: tuple[str, ...]
    known_tokens: int = 0


@dataclass(frozen=True, slots=True)
class FixedTokens:
    value: int


TokenValue = int | TokenTexts | FixedTokens


@dataclass(frozen=True, slots=True)
class Draft:
    session_id: str
    turn_id: str
    ordinal: int
    request: object
    estimated_input_tokens: TokenValue
    reference_output_tokens: TokenValue | None
    input_kind: InputKind = "chat"
    context_mode: ContextMode = "snapshot"
    recorded_response: object | None = None
    created_at: datetime | None = None
    metadata: Metadata = field(default_factory=dict)


class _RecordError(Exception):
    def __init__(self, source_order: int, error: BaseException) -> None:
        self.source_order, self.error = source_order, error
        super().__init__(str(error))


class _TokenizerState:
    def __init__(self, ctx: StageContext) -> None:
        self.ctx = ctx
        self.tokenizer: Tokenizer | None = None

    def encode(self, values: list[str]) -> list[int]:
        tokenizer = self.tokenizer
        if tokenizer is None:
            tokenizer = self.tokenizer = load_tokenizer(self.ctx)
        encoded = tokenizer.encode_batch(values, add_special_tokens=False)
        return [len(value.ids) for value in encoded]


_END = object()
_MICROBATCH_ROWS = 16
_MICROBATCH_BYTES = 4 * 1024**2
_MAX_RECORD_BYTES = 16 * 1024**2
_MAX_DRAFTS_PER_RECORD = 128


class AdapterNormalization:
    def transform(self, source, run: Run, ctx: StageContext):
        async def generate():
            rows: list[dict[str, object]] = []
            batch_rows, _, _ = streaming_settings(ctx.run.config)
            async for row in self.canonical_rows(source, run, ctx):
                rows.append(row)
                if len(rows) >= batch_rows:
                    yield await _emit(rows, ctx)
                    rows = []
            if rows:
                yield await _emit(rows, ctx)
        return generate()

    async def canonical_rows(
        self, source, run: Run, ctx: StageContext,
    ) -> AsyncIterator[dict[str, object]]:
        queue: janus.Queue = janus.Queue(maxsize=1)
        executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="benchmark-normalization-prepare",
        )
        tokenizer, loop = _TokenizerState(ctx), asyncio.get_running_loop()
        stop = threading.Event()

        async def produce() -> None:
            try:
                async for batch in source.batches():
                    await loop.run_in_executor(
                        executor,
                        _prepare_loader_batch,
                        self,
                        batch,
                        ctx.settings,
                        tokenizer,
                        queue.sync_q,
                        stop,
                    )
            except asyncio.CancelledError:
                return
            except BaseException as exc:
                await queue.async_q.put(exc)
                return
            await queue.async_q.put(_END)

        producer = asyncio.create_task(produce(), name="normalization-prepare")
        try:
            while True:
                item = await queue.async_q.get()
                if item is _END:
                    break
                if isinstance(item, BaseException):
                    if isinstance(item, _RecordError):
                        await _emit_record_error(item, ctx)
                        raise item.error
                    raise item
                rows, taken = item
                taken.set()
                for row in await _canonical_batch(rows, run, ctx):
                    yield row
        finally:
            stop.set()
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
            await asyncio.to_thread(executor.shutdown, wait=True, cancel_futures=True)
            queue.close()
            await queue.wait_closed()

    def normalize_record(
        self, record: Mapping[str, Any], source_order: int,
        settings: Mapping[str, Any],
    ) -> Iterable[Draft]:
        raise NotImplementedError


async def _emit_record_error(error: _RecordError, ctx: StageContext) -> None:
    await ctx.run.events.emit(
        NORMALIZATION_RECORD_FAILED,
        stage="normalization",
        data={
            "source_order": error.source_order,
            "error": f"{type(error.error).__name__}: {error.error}",
        },
    )


def _prepare_record(adapter, batch, settings, tokenizer) -> list[tuple[int, Draft]]:
    if SOURCE_ORDER_COLUMN not in batch.schema.names:
        raise TypeError(f"loader output is missing {SOURCE_ORDER_COLUMN}")
    if batch.num_rows != 1:
        raise ValueError("normalization preparation requires one source record")
    order_column = batch.column(batch.schema.get_field_index(SOURCE_ORDER_COLUMN))
    source_order = int(order_column[0].as_py())
    try:
        record = {}
        for name in batch.schema.names:
            if name == SOURCE_ORDER_COLUMN:
                continue
            field_type = batch.schema.field(name).type
            value = batch.column(batch.schema.get_field_index(name))[0].as_py()
            if getattr(field_type, "extension_name", None) == "arrow.json":
                value = json.loads(value)
            record[name] = value
        prepared = []
        for count, draft in enumerate(
            adapter.normalize_record(record, source_order, settings),
            1,
        ):
            if count > _MAX_DRAFTS_PER_RECORD:
                raise ValueError(
                    "normalization record produces more than "
                    f"{_MAX_DRAFTS_PER_RECORD} Drafts"
                )
            _validate_draft(draft)
            prepared.append((source_order, _dataset_tokens(record, draft)))
    except BaseException as exc:
        raise _RecordError(source_order, exc) from exc
    return _resolve_tokens(prepared, tokenizer)


def _prepare_loader_batch(
    adapter,
    batch,
    settings,
    tokenizer,
    output,
    stop,
) -> None:
    for microbatch in _normalization_batches(batch):
        for index in range(microbatch.num_rows):
            if stop.is_set():
                return
            rows = _prepare_record(
                adapter,
                microbatch.slice(index, 1),
                settings,
                tokenizer,
            )
            taken = threading.Event()
            while not stop.is_set():
                try:
                    output.put((rows, taken), timeout=0.1)
                    break
                except Full:
                    continue
            if stop.is_set():
                return
            while not stop.is_set() and not taken.wait(timeout=0.1):
                pass


def _normalization_batches(batch: pa.RecordBatch) -> Iterator[pa.RecordBatch]:
    if SOURCE_ORDER_COLUMN not in batch.schema.names:
        raise TypeError(f"loader output is missing {SOURCE_ORDER_COLUMN}")
    pending = [batch]
    while pending:
        value = pending.pop()
        if value.num_rows == 1:
            if value.nbytes > _MAX_RECORD_BYTES:
                order = value.column(SOURCE_ORDER_COLUMN)[0].as_py()
                raise _RecordError(
                    int(order),
                    ValueError(
                        f"source record is {value.nbytes} bytes; "
                        f"normalization limit is {_MAX_RECORD_BYTES} bytes"
                    ),
                )
            yield value
            continue
        if value.num_rows <= _MICROBATCH_ROWS and value.nbytes <= _MICROBATCH_BYTES:
            yield value
            continue
        midpoint = value.num_rows // 2
        pending.append(value.slice(midpoint))
        pending.append(value.slice(0, midpoint))


def _validate_draft(draft: Draft) -> None:
    if draft.ordinal < 0:
        raise ValueError("turn ordinal must be non-negative")
    if draft.context_mode == "recorded" and draft.recorded_response is None:
        raise ValueError("recorded context requires a recorded assistant response")


def _dataset_tokens(record: Mapping[str, Any], draft: Draft) -> Draft:
    input_count = _declared_token(record, "prompt_tokens", "input_tokens")
    output_count = _declared_token(record, "completion_tokens", "output_tokens")
    return replace(
        draft,
        estimated_input_tokens=_choose_token(draft.estimated_input_tokens, input_count),
        reference_output_tokens=(
            _choose_token(draft.reference_output_tokens, output_count)
            if draft.reference_output_tokens is not None else output_count
        ),
    )


def _choose_token(fallback: TokenValue, declared: int | None) -> TokenValue:
    if isinstance(fallback, FixedTokens):
        return fallback.value
    return fallback if declared is None else declared


def _declared_token(
    record: Mapping[str, Any], usage_name: str, top_level_name: str,
) -> int | None:
    usage = record.get("usage")
    if usage is not None:
        if not isinstance(usage, Mapping):
            raise TypeError("usage must be an object")
        value = usage.get(usage_name)
        if value is not None:
            return _token_integer(value, f"usage.{usage_name}")
    value = record.get(top_level_name)
    return _token_integer(value, top_level_name) if value is not None else None


def _resolve_tokens(prepared, tokenizer) -> list[tuple[int, Draft]]:
    texts, plans = [], []
    for _, draft in prepared:
        input_plan = _token_plan(draft.estimated_input_tokens, "input token count")
        output_plan = (
            _token_plan(draft.reference_output_tokens, "output token count")
            if draft.reference_output_tokens is not None else None
        )
        plans.append((input_plan, output_plan))
        for plan in (input_plan, output_plan):
            if isinstance(plan, TokenTexts):
                texts.extend(plan.texts)
    lengths, resolved = iter(tokenizer.encode(texts) if texts else ()), []
    for (source_order, draft), (input_plan, output_plan) in zip(prepared, plans):
        resolved.append((source_order, replace(
            draft,
            estimated_input_tokens=_resolve_token(input_plan, lengths),
            reference_output_tokens=(
                _resolve_token(output_plan, lengths) if output_plan is not None else None
            ),
        )))
    return resolved


def _token_plan(value: TokenValue, name: str) -> int | TokenTexts:
    if isinstance(value, FixedTokens):
        return _token_integer(value.value, name)
    if isinstance(value, TokenTexts):
        _token_integer(value.known_tokens, name)
        return value
    return _token_integer(value, name)


def _resolve_token(plan: int | TokenTexts, lengths: Iterator[int]) -> int:
    if isinstance(plan, int):
        return plan
    return plan.known_tokens + sum(next(lengths) for _ in plan.texts)


async def _canonical_batch(prepared, run: Run, ctx: StageContext):
    payloads, positions = [], []
    for _, draft in prepared:
        request_index = len(payloads)
        payloads.append(json_chunks(draft.request))
        response_index = None
        if draft.recorded_response is not None:
            response_index = len(payloads)
            payloads.append(json_chunks(draft.recorded_response))
        positions.append((request_index, response_index))
    refs = await ctx.run.payloads.append_many(payloads)
    return [
        _canonical_row(
            draft, source_order, run, refs[request_index],
            refs[response_index] if response_index is not None else None,
        )
        for (source_order, draft), (request_index, response_index)
        in zip(prepared, positions)
    ]


def _canonical_row(
    draft: Draft, source_order: int, run: Run,
    request_ref: PayloadRef, response_ref: PayloadRef | None,
) -> dict[str, object]:
    metadata = {
        "source_order": source_order,
        "source_session_id": draft.session_id,
        "source_turn_id": draft.turn_id,
        **draft.metadata,
    }
    return {
        "source_order": source_order,
        "session_id": f"{run.id}:{draft.session_id}",
        "turn_id": f"{run.id}:{draft.turn_id}",
        "turn_ordinal": draft.ordinal,
        "input_kind": draft.input_kind,
        "context_mode": draft.context_mode,
        "request_payload_ref": request_ref.value,
        "request_payload_bytes": request_ref.byte_length,
        "recorded_response_payload_ref": response_ref.value if response_ref else None,
        "recorded_response_payload_bytes": response_ref.byte_length if response_ref else None,
        "estimated_input_tokens": draft.estimated_input_tokens,
        "reference_output_tokens": draft.reference_output_tokens,
        "created_at": draft.created_at,
        "metadata_json": json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
    }


async def _emit(rows: list[dict[str, object]], ctx: StageContext) -> pa.RecordBatch:
    output = pa.RecordBatch.from_pylist(rows, schema=CANONICAL_SCHEMA)
    await ctx.run.events.emit(
        NORMALIZATION_BATCH_COMPLETED, stage="normalization",
        data={"rows": output.num_rows, "metadata_bytes": output.nbytes},
    )
    return output


async def json_chunks(value: object):
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
    buffer, pending, characters = bytearray(), [], 0
    for text in chain(encoder.iterencode(value), (None,)):
        if text is not None:
            pending.append(text)
            characters += len(text)
            if characters < CHUNK_BYTES:
                continue
        data = "".join(pending).encode()
        pending.clear()
        characters = 0
        start = 0
        if buffer:
            take = min(CHUNK_BYTES - len(buffer), len(data))
            buffer.extend(data[:take])
            start = take
            if len(buffer) == CHUNK_BYTES:
                yield bytes(buffer)
                buffer.clear()
        while start + CHUNK_BYTES <= len(data):
            yield data[start:start + CHUNK_BYTES]
            start += CHUNK_BYTES
        buffer.extend(data[start:])
    if buffer:
        yield bytes(buffer)


def token_texts(*values: str, known_tokens: int = 0) -> TokenTexts:
    if not all(isinstance(value, str) for value in values):
        raise TypeError("tokenizer inputs must be text")
    return TokenTexts(tuple(values), _token_integer(known_tokens, "known token count"))


def fixed_tokens(value: int) -> FixedTokens:
    return FixedTokens(_token_integer(value, "fixed token count"))


def message_tokens(message: Mapping[str, Any], fallback_text: str) -> TokenValue:
    value = message.get("token_count")
    return token_texts(fallback_text) if value is None else _token_integer(
        value, "message token_count",
    )


def combine_tokens(*values: TokenValue) -> TokenValue:
    known, texts = 0, []
    for value in values:
        if isinstance(value, FixedTokens):
            known += value.value
        elif isinstance(value, TokenTexts):
            known += value.known_tokens
            texts.extend(value.texts)
        else:
            known += _token_integer(value, "token count")
    return TokenTexts(tuple(texts), known) if texts else known


def compact_json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _token_integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be a non-negative integer")
    if value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def required_text(record: Mapping[str, Any], name: str) -> str:
    value = record.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be non-empty text")
    return value


def optional_text(record: Mapping[str, Any], name: str) -> str | None:
    value = record.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text")
    return value or None


def parse_created(value: object) -> datetime:
    if isinstance(value, bool):
        raise TypeError("created must be an epoch timestamp or ISO-8601 text")
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("created must include a timezone")
        return parsed.astimezone(timezone.utc)
    raise TypeError("created must be an epoch timestamp or ISO-8601 text")


def setting_bool(settings: Mapping[str, Any], name: str) -> bool:
    value = settings.get(name, False)
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be boolean")
    return value


__all__ = [
    "AdapterNormalization", "Draft", "combine_tokens", "compact_json_text",
    "fixed_tokens", "json_chunks", "message_tokens", "optional_text",
    "parse_created", "required_text", "setting_bool", "token_texts",
]
