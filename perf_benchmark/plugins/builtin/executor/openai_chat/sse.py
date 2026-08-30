from __future__ import annotations

import codecs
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


async def consume(
    response,
    turn: Turn,
    ctx: TrialContext,
    *,
    session_id: str,
) -> list[dict]:
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    content: list[str] = []
    reasoning: list[str] = []
    role = "assistant"
    usage: dict[str, Any] | None = None
    done = False
    last_received_ns = perf_counter_ns()
    async for received in response.chunks():
        last_received_ns = received.received_ns
        buffer += decoder.decode(received.data)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            done, event = _event(line.rstrip("\r"))
            if event is not None:
                role, usage = await _apply(
                    event,
                    turn,
                    ctx,
                    session_id,
                    content,
                    reasoning,
                    role,
                    usage,
                    received.received_ns,
                )
            if done:
                break
        if done:
            break
    buffer += decoder.decode(b"", final=True)
    if not done and buffer.strip():
        _, event = _event(buffer.rstrip("\r"))
        if event is not None:
            role, usage = await _apply(
                event,
                turn,
                ctx,
                session_id,
                content,
                reasoning,
                role,
                usage,
                last_received_ns,
            )
    if turn.measurements.get("chunk_count", 0) == 0:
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
    message: dict[str, Any] = {
        "role": role,
        "content": "".join(content),
    }
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    return [message]


def _event(line: str) -> tuple[bool, dict[str, Any] | None]:
    stripped = line.strip()
    if (
        not stripped
        or stripped.startswith(":")
        or not stripped.startswith("data:")
    ):
        return False, None
    data = stripped[5:].strip()
    if data == "[DONE]":
        return True, None
    try:
        value = json.loads(data)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"invalid OpenAI stream event: {data[:200]}"
        ) from exc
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
    content: list[str],
    reasoning: list[str],
    role: str,
    usage: dict[str, Any] | None,
    observed_ns: int,
) -> tuple[str, dict[str, Any] | None]:
    if isinstance(event.get("usage"), dict):
        usage = dict(event["usage"])
    emitted = False
    chars = 0
    for choice in event.get("choices", []):
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta", {})
        if isinstance(delta, dict):
            if delta.get("role"):
                role = str(delta["role"])
            text = delta.get("content")
            thought = delta.get("reasoning_content")
            if not isinstance(thought, str) or not thought:
                thought = delta.get("reasoning")
            if isinstance(text, str) and text:
                content.append(text)
                chars += len(text)
                emitted = True
            if isinstance(thought, str) and thought:
                reasoning.append(thought)
                chars += len(thought)
                emitted = True
    if emitted:
        first = "first_output_ns" not in turn.measurements
        turn.measurements.setdefault("first_output_ns", observed_ns)
        turn.measurements["chunk_count"] = (
            int(turn.measurements.get("chunk_count", 0)) + 1
        )
        await ctx.record(
            "stream.chunk",
            at_ns=observed_ns,
            session_id=session_id,
            turn_id=turn.id,
            data={"output_chars": chars},
        )
        if first:
            await ctx.events.emit(
                REQUEST_FIRST_OUTPUT,
                stage="executor",
                session_id=session_id,
                turn_id=turn.id,
                at_ns=observed_ns,
            )
        await ctx.events.emit(
            STREAM_CHUNK_RECEIVED,
            stage="executor",
            session_id=session_id,
            turn_id=turn.id,
            at_ns=observed_ns,
            data={
                "chunk_index": turn.measurements["chunk_count"],
                "output_chars": chars,
            },
        )
    return role, usage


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


__all__ = ["consume"]
