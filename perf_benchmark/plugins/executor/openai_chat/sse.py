from __future__ import annotations

import json
from time import perf_counter_ns
from typing import Any

from perf_benchmark.core.lifecycle import (
    REQUEST_FIRST_OUTPUT,
    STREAM_CHUNK_RECEIVED,
    USAGE_RECEIVED,
)
from perf_benchmark.core.models import Turn
from perf_benchmark.pipeline.context import TrialContext
from perf_benchmark.pipeline.payloads import PayloadRef

MAX_EVENT_BYTES = 1024 * 1024
CHUNK_FACT_BATCH = 64


async def consume(
    response,
    turn: Turn,
    ctx: TrialContext,
    *,
    session_id: str,
    retain_output: bool,
) -> tuple[PayloadRef | None, int, int]:
    buffer = bytearray()
    usage: dict[str, Any] | None = None
    done = False
    output_chars = 0
    samples: list[tuple[int, int, int]] = []
    last_received_ns = perf_counter_ns()
    writer = (
        await ctx.payloads.response_writer(session_id)
        if retain_output
        else None
    )
    try:
        async for received in response.chunks():
            last_received_ns = received.received_ns
            buffer.extend(received.data)
            while True:
                newline = buffer.find(b"\n")
                if newline < 0:
                    if len(buffer) > MAX_EVENT_BYTES:
                        raise RuntimeError("OpenAI SSE event exceeds 1 MiB")
                    break
                line = bytes(buffer[:newline]).rstrip(b"\r")
                del buffer[:newline + 1]
                if len(line) > MAX_EVENT_BYTES:
                    raise RuntimeError("OpenAI SSE event exceeds 1 MiB")
                done, event = _event(line)
                if event is not None:
                    usage, chars = await _apply(
                        event,
                        turn,
                        ctx,
                        session_id,
                        usage,
                        received.received_ns,
                        writer,
                        samples,
                    )
                    output_chars += chars
                if done:
                    break
            if done:
                break
        if not done and buffer.strip():
            if len(buffer) > MAX_EVENT_BYTES:
                raise RuntimeError("OpenAI SSE event exceeds 1 MiB")
            _, event = _event(bytes(buffer).rstrip(b"\r"))
            if event is not None:
                usage, chars = await _apply(
                    event,
                    turn,
                    ctx,
                    session_id,
                    usage,
                    last_received_ns,
                    writer,
                    samples,
                )
                output_chars += chars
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
        response_ref = await writer.finish() if writer is not None else None
        return response_ref, output_chars, stream_finished_ns
    except BaseException:
        if writer is not None:
            await writer.abort()
        raise
    finally:
        await _flush_samples(ctx, session_id, turn.id, samples)


def _event(line: bytes) -> tuple[bool, dict[str, Any] | None]:
    stripped = line.strip()
    if (
        not stripped
        or stripped.startswith(b":")
        or not stripped.startswith(b"data:")
    ):
        return False, None
    data = stripped[5:].strip()
    if data == b"[DONE]":
        return True, None
    try:
        value = json.loads(data)
    except json.JSONDecodeError as exc:
        excerpt = data[:200].decode(errors="replace")
        raise RuntimeError(f"invalid OpenAI stream event: {excerpt}") from exc
    if not isinstance(value, dict):
        raise TypeError("OpenAI stream event must be an object")
    if "error" in value:
        raise RuntimeError(f"OpenAI stream error: {value['error']}")
    return False, value


async def _apply(
    event: dict[str, Any],
    turn: Turn,
    ctx: TrialContext,
    session_id: str,
    usage: dict[str, Any] | None,
    observed_ns: int,
    writer,
    samples: list[tuple[int, int, int]],
) -> tuple[dict[str, Any] | None, int]:
    if isinstance(event.get("usage"), dict):
        usage = dict(event["usage"])
    emitted = False
    chars = 0
    for choice in event.get("choices", []):
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta", {})
        if not isinstance(delta, dict):
            continue
        text = delta.get("content")
        thought = delta.get("reasoning_content")
        if not isinstance(thought, str) or not thought:
            thought = delta.get("reasoning")
        if isinstance(text, str) and text:
            if writer is not None:
                await writer.write_content(text)
            chars += len(text)
            emitted = True
        if isinstance(thought, str) and thought:
            chars += len(thought)
            emitted = True
    if emitted:
        first = turn.measurements.request.chunk_count == 0
        if first:
            turn.measurements.request.first_output_ns = observed_ns
        turn.measurements.request.chunk_count += 1
        turn.measurements.request.last_output_ns = observed_ns
        samples.append((turn.measurements.request.chunk_count, observed_ns, chars))
        if len(samples) >= CHUNK_FACT_BATCH:
            await _flush_samples(ctx, session_id, turn.id, samples)
        if first:
            await ctx.events.emit(
                REQUEST_FIRST_OUTPUT,
                stage="executor",
                session_id=session_id,
                turn_id=turn.id,
                at_ns=observed_ns,
            )
        if ctx.events.has_subscribers(STREAM_CHUNK_RECEIVED):
            await ctx.events.emit(
                STREAM_CHUNK_RECEIVED,
                stage="executor",
                session_id=session_id,
                turn_id=turn.id,
                at_ns=observed_ns,
                data={
                    "chunk_index": turn.measurements.request.chunk_count,
                    "output_chars": chars,
                },
            )
    return usage, chars


async def _flush_samples(
    ctx: TrialContext,
    session_id: str,
    turn_id: str,
    samples: list[tuple[int, int, int]],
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
