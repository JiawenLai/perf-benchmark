from __future__ import annotations

import json
from time import perf_counter_ns
from typing import Any

import orjson

from perf_benchmark.core.lifecycle import (
    REQUEST_FIRST_OUTPUT,
    STREAM_CHUNK_RECEIVED,
    USAGE_RECEIVED,
)
from perf_benchmark.core.models import Turn
from perf_benchmark.pipeline.context import TrialContext

MAX_EVENT_BYTES = 1024 * 1024
CHUNK_FACT_BATCH = 64


async def consume(
    response,
    turn: Turn,
    ctx: TrialContext,
    *,
    session_id: str,
    retain_output: bool,
) -> tuple[bytes | None, int, int]:
    buffer = b""
    usage: dict[str, Any] | None = None
    done = False
    output_chars = 0
    samples: list[tuple[int, int, int]] = []
    last_received_ns = perf_counter_ns()
    content_parts: list[str] | None = [] if retain_output else None
    observe_chunks = ctx.events.has_subscribers(STREAM_CHUNK_RECEIVED)
    try:
        async for chunk in response.chunks():
            received_ns = perf_counter_ns()
            last_received_ns = received_ns
            data = buffer + chunk if buffer else chunk
            start = 0
            while True:
                newline = data.find(b"\n", start)
                if newline < 0:
                    buffer = data[start:]
                    if len(buffer) > MAX_EVENT_BYTES:
                        raise RuntimeError("OpenAI SSE event exceeds 1 MiB")
                    break
                line = data[start:newline]
                start = newline + 1
                if not line:
                    continue
                if line.endswith(b"\r"):
                    line = line[:-1]
                if len(line) > MAX_EVENT_BYTES:
                    raise RuntimeError("OpenAI SSE event exceeds 1 MiB")
                done, event = _event(line)
                if event is not None:
                    usage, chars, first = _apply(
                        event,
                        turn,
                        usage,
                        received_ns,
                        content_parts,
                        samples,
                    )
                    output_chars += chars
                    if first or len(samples) >= CHUNK_FACT_BATCH:
                        await _after_output(
                            turn,
                            ctx,
                            session_id,
                            received_ns,
                            samples,
                            first,
                            observe_chunks,
                        )
                if done:
                    buffer = b""
                    break
            if done:
                break
        if not done and buffer.strip():
            if len(buffer) > MAX_EVENT_BYTES:
                raise RuntimeError("OpenAI SSE event exceeds 1 MiB")
            _, event = _event(bytes(buffer).rstrip(b"\r"))
            if event is not None:
                usage, chars, first = _apply(
                    event,
                    turn,
                    usage,
                    last_received_ns,
                    content_parts,
                    samples,
                )
                output_chars += chars
                if first or len(samples) >= CHUNK_FACT_BATCH:
                    await _after_output(
                        turn,
                        ctx,
                        session_id,
                        last_received_ns,
                        samples,
                        first,
                        observe_chunks,
                    )
        if turn.measurements.request.chunk_count == 0:
            raise RuntimeError("OpenAI stream completed without output chunks")
        if usage is not None:
            _record_usage(turn, usage)
            await ctx.record(
                "usage.received",
                session_id=session_id,
                turn_id=turn.id,
                data=turn.usage,
            )
            await ctx.events.emit(
                USAGE_RECEIVED,
                stage="executor",
                session_id=session_id,
                turn_id=turn.id,
                data=turn.usage,
            )
        stream_finished_ns = last_received_ns
        continuation = (
            json.dumps(
                {
                    "role": "assistant",
                    "content": "".join(content_parts),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            if content_parts is not None
            else None
        )
        return continuation, output_chars, stream_finished_ns
    finally:
        await _flush_samples(
            ctx,
            session_id,
            turn.id,
            samples,
            observe_chunks,
        )


def _event(line: bytes) -> tuple[bool, dict[str, Any] | None]:
    if (
        not line
        or line.startswith(b":")
        or not line.startswith(b"data:")
    ):
        return False, None
    data = line[5:]
    if data.startswith(b" "):
        data = data[1:]
    if data == b"[DONE]":
        return True, None
    try:
        value = orjson.loads(data)
    except orjson.JSONDecodeError as exc:
        excerpt = data[:200].decode(errors="replace")
        raise RuntimeError(f"invalid OpenAI stream event: {excerpt}") from exc
    if not isinstance(value, dict):
        raise TypeError("OpenAI stream event must be an object")
    if "error" in value:
        raise RuntimeError(f"OpenAI stream error: {value['error']}")
    return False, value


def _apply(
    event: dict[str, Any],
    turn: Turn,
    usage: dict[str, Any] | None,
    observed_ns: int,
    content_parts: list[str] | None,
    samples: list[tuple[int, int, int]],
) -> tuple[dict[str, Any] | None, int, bool]:
    event_usage = event.get("usage")
    if isinstance(event_usage, dict):
        usage = dict(event_usage)
    chars = 0
    choices = event.get("choices")
    if not isinstance(choices, list):
        return usage, chars, False
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            continue
        text = delta.get("content")
        thought = delta.get("reasoning_content")
        if not isinstance(thought, str) or not thought:
            thought = delta.get("reasoning")
        if isinstance(text, str) and text:
            if content_parts is not None:
                content_parts.append(text)
            chars += len(text)
        if isinstance(thought, str) and thought:
            chars += len(thought)
    if chars:
        request = turn.measurements.request
        first = request.chunk_count == 0
        if first:
            request.first_output_ns = observed_ns
        request.chunk_count += 1
        request.last_output_ns = observed_ns
        samples.append((request.chunk_count, observed_ns, chars))
        return usage, chars, first
    return usage, chars, False


async def _after_output(
    turn: Turn,
    ctx: TrialContext,
    session_id: str,
    observed_ns: int,
    samples: list[tuple[int, int, int]],
    first: bool,
    observe_chunks: bool,
) -> None:
    if len(samples) >= CHUNK_FACT_BATCH:
        await _flush_samples(
            ctx,
            session_id,
            turn.id,
            samples,
            observe_chunks,
        )
    if first:
        await ctx.events.emit(
            REQUEST_FIRST_OUTPUT,
            stage="executor",
            session_id=session_id,
            turn_id=turn.id,
            at_ns=observed_ns,
        )


async def _flush_samples(
    ctx: TrialContext,
    session_id: str,
    turn_id: str,
    samples: list[tuple[int, int, int]],
    observe_chunks: bool,
) -> None:
    if not samples:
        return
    batch = tuple(samples)
    samples.clear()
    await ctx.record(
        "stream.chunks",
        at_ns=batch[0][1],
        session_id=session_id,
        turn_id=turn_id,
        data={"samples": batch},
    )
    if observe_chunks:
        await ctx.events.emit(
            STREAM_CHUNK_RECEIVED,
            stage="executor",
            session_id=session_id,
            turn_id=turn_id,
            at_ns=batch[0][1],
            data={"samples": batch},
        )


def _record_usage(turn: Turn, usage: dict[str, Any]) -> None:
    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(name)
        if isinstance(value, int):
            turn.usage[name] = value
    details = usage.get("prompt_tokens_details")
    if (
        isinstance(details, dict)
        and isinstance(details.get("cached_tokens"), int)
    ):
        turn.usage["cached_tokens"] = details["cached_tokens"]


__all__ = ["CHUNK_FACT_BATCH", "MAX_EVENT_BYTES", "consume"]
