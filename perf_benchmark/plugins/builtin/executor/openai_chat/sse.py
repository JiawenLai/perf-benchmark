from __future__ import annotations

import codecs
import json
import logging
from time import perf_counter_ns
from typing import Any

import aiohttp

from perf_benchmark.core.lifecycle import (
    REQUEST_FIRST_OUTPUT,
    STREAM_CHUNK_RECEIVED,
    USAGE_RECEIVED,
)
from perf_benchmark.core.models import Turn
from perf_benchmark.pipeline.context import RunContext

logger = logging.getLogger("perf_benchmark.executor.openai.sse")


async def consume(
    response: aiohttp.ClientResponse,
    turn: Turn,
    ctx: RunContext,
    *,
    session_id: str,
    default_model: str,
) -> dict[str, Any]:
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    chunks = 0
    state: dict[str, Any] = {
        "id": None,
        "created": None,
        "model": default_model,
        "role": "assistant",
        "content": [],
        "reasoning": [],
        "finish_reason": None,
        "usage": None,
    }
    done = False
    async for raw in response.content.iter_any():
        buffer += decoder.decode(raw)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            done, event = _event(line.rstrip("\r"))
            if event is not None:
                chunks += 1
                await _apply(event, turn, state, ctx, session_id, chunks)
            if done:
                break
        if done:
            break
    buffer += decoder.decode(b"", final=True)
    if not done and buffer.strip():
        _, event = _event(buffer.rstrip("\r"))
        if event is not None:
            chunks += 1
            await _apply(event, turn, state, ctx, session_id, chunks)
    if chunks == 0:
        raise RuntimeError("OpenAI stream completed without data chunks")
    turn.measurements["stream_chunks"] = chunks
    if state["usage"] is not None:
        _record_usage(turn, state["usage"])
        await ctx.events.emit(
            USAGE_RECEIVED,
            stage="scheduler",
            session_id=session_id,
            turn_id=turn.id,
            data={
                key: turn.measurements[key]
                for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens")
                if key in turn.measurements
            },
        )
    message: dict[str, Any] = {"role": state["role"], "content": "".join(state["content"])}
    if state["reasoning"]:
        message["reasoning_content"] = "".join(state["reasoning"])
    result: dict[str, Any] = {
        "id": state["id"],
        "object": "chat.completion",
        "created": state["created"],
        "model": state["model"],
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": state["finish_reason"],
        }],
    }
    if state["usage"] is not None:
        result["usage"] = state["usage"]
    logger.info(
        "stream completed turn_id=%s chunks=%d output_chars=%d finish_reason=%s",
        turn.id, chunks, len(message["content"]), state["finish_reason"],
    )
    return result


def _event(line: str) -> tuple[bool, dict[str, Any] | None]:
    stripped = line.strip()
    if not stripped or stripped.startswith(":") or not stripped.startswith("data:"):
        return False, None
    data = stripped[5:].strip()
    if data == "[DONE]":
        return True, None
    try:
        value = json.loads(data)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid OpenAI stream event: {data[:200]}") from exc
    if not isinstance(value, dict):
        raise TypeError("OpenAI stream event must be an object")
    if "error" in value:
        raise RuntimeError(f"OpenAI stream error: {value['error']}")
    return False, value


async def _apply(
    event: dict[str, Any],
    turn: Turn,
    state: dict[str, Any],
    ctx: RunContext,
    session_id: str,
    chunk_index: int,
) -> None:
    if event.get("id"):
        state["id"] = str(event["id"])
    if isinstance(event.get("created"), int):
        state["created"] = event["created"]
    if event.get("model"):
        state["model"] = str(event["model"])
    if isinstance(event.get("usage"), dict):
        state["usage"] = dict(event["usage"])
    emitted = False
    output_chars = 0
    choices = event.get("choices", [])
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta", {})
            if isinstance(delta, dict):
                if delta.get("role"):
                    state["role"] = str(delta["role"])
                text = delta.get("content")
                if isinstance(text, str) and text:
                    state["content"].append(text)
                    output_chars += len(text)
                    emitted = True
                thought = delta.get("reasoning_content")
                if isinstance(thought, str) and thought:
                    state["reasoning"].append(thought)
                    output_chars += len(thought)
                    emitted = True
            if choice.get("finish_reason") is not None:
                state["finish_reason"] = choice["finish_reason"]
    if emitted:
        observed_ns = perf_counter_ns()
        first = "first_output_ns" not in turn.measurements
        turn.measurements.setdefault("output_chunk_offsets_ns", []).append(observed_ns)
        turn.measurements.setdefault("first_output_ns", observed_ns)
        if first:
            await ctx.events.emit(
                REQUEST_FIRST_OUTPUT,
                stage="scheduler",
                session_id=session_id,
                turn_id=turn.id,
                data={"chunk_index": chunk_index},
                at_ns=observed_ns,
            )
        await ctx.events.emit(
            STREAM_CHUNK_RECEIVED,
            stage="scheduler",
            session_id=session_id,
            turn_id=turn.id,
            data={"chunk_index": chunk_index, "output_chars": output_chars},
            at_ns=observed_ns,
        )
        logger.debug("stream output observed turn_id=%s chunk=%d chars=%d", turn.id, chunk_index, output_chars)


def _record_usage(turn: Turn, usage: dict[str, Any]) -> None:
    for source in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(source)
        if isinstance(value, int):
            turn.measurements[source] = value
    details = usage.get("prompt_tokens_details")
    if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
        turn.measurements["cached_tokens"] = details["cached_tokens"]


__all__ = ["consume"]
