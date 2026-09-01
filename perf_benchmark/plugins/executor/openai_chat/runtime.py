from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import json
import os
from time import perf_counter_ns
from typing import Any

from perf_benchmark.core.lifecycle import (
    REQUEST_BEFORE_SEND,
    REQUEST_CANCELLED,
    REQUEST_COMPLETED,
    REQUEST_FAILED,
    REQUEST_FIRST_OUTPUT,
    REQUEST_STARTED,
    USAGE_RECEIVED,
)
from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.context import TrialContext
from perf_benchmark.pipeline.contracts import TurnExecutionResult
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins.executor.openai_chat.sse import consume
from perf_benchmark.runtime.http import HttpTransport, PreparedBody

_MAX_INLINE_PARAMETERS_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class _PreparedRequest:
    url: str
    headers: dict[str, str]
    body: PreparedBody


class OpenAIChatRuntime:
    def __init__(self, settings: dict[str, Any]) -> None:
        if not settings.get("base_url") or not settings.get("model"):
            raise ValueError("base_url and model are required")
        self.stream = bool(settings.get("stream", True))
        self.url = (
            f"{str(settings['base_url']).rstrip('/')}/v1/chat/completions"
        )
        self.model = str(settings["model"])
        defaults = settings.get("request_defaults", {})
        headers = settings.get("headers", {})
        if not isinstance(defaults, dict) or not isinstance(headers, dict):
            raise TypeError("request_defaults and headers must be objects")
        if "messages" in defaults:
            raise ValueError("request_defaults must not contain messages")
        self.defaults = dict(defaults)
        self.headers = {
            str(key): str(value) for key, value in headers.items()
        }
        self.api_key = os.getenv(
            str(settings.get("api_key_env", "PERF_TARGET_API_KEY"))
        )
        self.transport = HttpTransport(
            float(settings.get("timeout_seconds", 300.0))
        )
        self._json_parse_lock = asyncio.Lock()

    async def prepare(self, run: Run, ctx: TrialContext) -> None:
        del run, ctx
        await self.transport.prepare()

    async def prepare_turn(
        self,
        session: Session,
        turn: Turn,
        ctx: TrialContext,
    ) -> _PreparedRequest:
        if turn.input_kind != "chat":
            raise TypeError(
                f"openai-chat requires chat input, got {turn.input_kind}"
            )
        max_tokens = turn.reference_output_tokens
        if not isinstance(max_tokens, int) or max_tokens <= 0:
            raise ValueError(
                f"{turn.id}: reference_output_tokens must be positive"
            )
        stream_options = self.defaults.get("stream_options", {})
        if not isinstance(stream_options, dict):
            raise TypeError(
                "request_defaults.stream_options must be an object"
            )
        parameters = {
            **self.defaults,
            "model": self.model,
            "max_tokens": max_tokens,
            "stream": self.stream,
        }
        if self.stream:
            parameters["stream_options"] = {
                **stream_options,
                "include_usage": True,
            }
        headers = dict(self.headers)
        if self.api_key:
            headers.setdefault("Authorization", f"Bearer {self.api_key}")
        request = await ctx.events.intercept(
            REQUEST_BEFORE_SEND,
            {
                "url": self.url,
                "headers": headers,
                "parameters": parameters,
            },
            stage="executor",
            session_id=session.id,
            turn_id=turn.id,
        )
        if not isinstance(request, Mapping):
            raise TypeError("request.before_send must return a mapping")
        url = request.get("url")
        headers_value = request.get("headers")
        parameters_value = request.get("parameters")
        if (
            not isinstance(url, str)
            or not isinstance(headers_value, Mapping)
            or not isinstance(parameters_value, Mapping)
        ):
            raise TypeError(
                "request.before_send requires url, headers and parameters"
            )
        if "messages" in parameters_value:
            raise ValueError("request parameters must not contain messages")
        if turn.context_mode == "snapshot":
            body = await _snapshot_body(
                parameters_value,
                turn.request_payload_ref,
                ctx.payloads,
            )
        else:
            refs = _message_refs(session, turn)
            body = await _request_body(
                parameters_value, refs, ctx.payloads,
            )
        return _PreparedRequest(
            url=url,
            headers={str(key): str(value) for key, value in headers_value.items()},
            body=body,
        )

    async def execute_turn(
        self,
        session: Session,
        turn: Turn,
        prepared: object,
        ctx: TrialContext,
    ) -> TurnExecutionResult:
        if not isinstance(prepared, _PreparedRequest):
            raise TypeError("openai-chat requires a prepared request")
        request = self.transport.post(
            prepared.url,
            body=prepared.body,
            headers=prepared.headers,
        )
        try:
            async with request as response:
                await self._started(
                    turn,
                    ctx,
                    session.id,
                    response.request_started_ns,
                )
                turn.measurements.request.http_status = response.status
                if response.status >= 400:
                    raise RuntimeError(
                        f"HTTP {response.status}: {await response.text()}"
                    )
                retain_output = (
                    turn.context_mode == "live"
                    and session.turns[-1] is not turn
                )
                if self.stream:
                    response_ref, output_chars, stream_finished_ns = await consume(
                        response,
                        turn,
                        ctx,
                        session_id=session.id,
                        retain_output=retain_output,
                    )
                else:
                    response_ref, output_chars, stream_finished_ns = (
                        await self._consume_json(
                            response,
                            turn,
                            ctx,
                            session_id=session.id,
                            retain_output=retain_output,
                        )
                    )
        except asyncio.CancelledError:
            await self._started_if_available(turn, ctx, session.id, request)
            await self._finished(turn, ctx, session.id, "cancelled")
            await ctx.events.emit(
                REQUEST_CANCELLED,
                stage="executor",
                session_id=session.id,
                turn_id=turn.id,
                at_ns=turn.measurements.request.stream_finished_ns,
            )
            raise
        except Exception as exc:
            await self._started_if_available(turn, ctx, session.id, request)
            await self._finished(turn, ctx, session.id, "failed")
            await ctx.events.emit(
                REQUEST_FAILED,
                stage="executor",
                session_id=session.id,
                turn_id=turn.id,
                at_ns=turn.measurements.request.stream_finished_ns,
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        await self._finished(
            turn,
            ctx,
            session.id,
            "succeeded",
            at_ns=stream_finished_ns,
        )
        await ctx.events.emit(
            REQUEST_COMPLETED,
            stage="executor",
            session_id=session.id,
            turn_id=turn.id,
            at_ns=turn.measurements.request.stream_finished_ns,
            data={"http_status": turn.measurements.request.http_status},
        )
        return TurnExecutionResult(response_ref, output_chars)

    @staticmethod
    async def _started(
        turn: Turn,
        ctx: TrialContext,
        session_id: str,
        started_ns: int,
    ) -> None:
        if turn.measurements.request.started_ns is not None:
            return
        turn.measurements.request.started_ns = started_ns
        await ctx.record(
            "request.started",
            at_ns=started_ns,
            session_id=session_id,
            turn_id=turn.id,
        )
        await ctx.events.emit(
            REQUEST_STARTED,
            stage="executor",
            session_id=session_id,
            turn_id=turn.id,
            at_ns=started_ns,
        )

    @classmethod
    async def _started_if_available(
        cls,
        turn: Turn,
        ctx: TrialContext,
        session_id: str,
        request,
    ) -> None:
        started_ns = request.request_started_ns
        if started_ns is not None:
            await cls._started(turn, ctx, session_id, started_ns)

    @staticmethod
    async def _finished(
        turn: Turn,
        ctx: TrialContext,
        session_id: str,
        status: str,
        at_ns: int | None = None,
    ) -> None:
        finished_ns = at_ns if at_ns is not None else perf_counter_ns()
        turn.measurements.request.stream_finished_ns = finished_ns
        await ctx.record(
            "request.finished",
            at_ns=finished_ns,
            session_id=session_id,
            turn_id=turn.id,
            data={"status": status},
        )

    async def close(self) -> None:
        await self.transport.close()

    async def _consume_json(
        self,
        response,
        turn: Turn,
        ctx: TrialContext,
        *,
        session_id: str,
        retain_output: bool,
    ) -> tuple[PayloadRef | None, int, int]:
        writer = await ctx.payloads.temporary_writer()
        first_ns: int | None = None
        finished_ns = perf_counter_ns()
        try:
            async for received in response.chunks():
                if received.data:
                    first_ns = first_ns or received.received_ns
                    finished_ns = received.received_ns
                    await writer.write(received.data)
            temporary_ref = await writer.finish()
        except BaseException:
            await writer.abort()
            raise
        if first_ns is None:
            await ctx.payloads.release(temporary_ref)
            raise RuntimeError("OpenAI JSON response is empty")
        turn.measurements.request.first_output_ns = first_ns
        turn.measurements.request.last_output_ns = first_ns
        turn.measurements.request.chunk_count = 1
        await ctx.record(
            "stream.chunks",
            at_ns=first_ns,
            session_id=session_id,
            turn_id=turn.id,
            data={"samples": ((1, first_ns, 0),), "source": "response_body"},
        )
        await ctx.events.emit(
            REQUEST_FIRST_OUTPUT,
            stage="executor",
            session_id=session_id,
            turn_id=turn.id,
            at_ns=first_ns,
        )
        try:
            async with self._json_parse_lock:
                body = b"".join([
                    chunk async for chunk in ctx.payloads.read(temporary_ref)
                ])
                value = json.loads(body)
                del body
            if not isinstance(value, dict):
                raise TypeError("OpenAI JSON response must be an object")
            choices = value.get("choices")
            if not isinstance(choices, list) or not choices:
                raise RuntimeError("OpenAI JSON response has no choices")
            choice = choices[0]
            if not isinstance(choice, dict):
                raise RuntimeError("OpenAI JSON response choice must be an object")
            message = choice.get("message")
            if not isinstance(message, dict):
                raise RuntimeError("OpenAI JSON response has no message")
            content = message.get("content")
            if not isinstance(content, str):
                content = ""
            reasoning = message.get(
                "reasoning_content",
                message.get("reasoning", ""),
            )
            if not isinstance(reasoning, str):
                reasoning = ""
            response_ref = None
            if retain_output:
                output = await ctx.payloads.response_writer(session_id)
                await output.write_content(content)
                response_ref = await output.finish()
            usage = value.get("usage")
            if isinstance(usage, dict):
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
            return response_ref, len(content) + len(reasoning), finished_ns
        finally:
            await ctx.payloads.release(temporary_ref)


def _message_refs(session: Session, current: Turn) -> tuple[PayloadRef, ...]:
    refs: list[PayloadRef] = []
    found = False
    for turn in session.turns:
        refs.append(turn.request_payload_ref)
        if turn is current:
            found = True
            break
        if current.context_mode == "recorded":
            response_ref = turn.recorded_response_payload_ref
            if response_ref is None:
                raise RuntimeError(
                    f"recorded Turn payload is unavailable: {turn.id}"
                )
        elif current.context_mode == "live":
            if turn.status != "succeeded" or turn.response_payload_ref is None:
                raise RuntimeError(
                    f"previous Turn payload is unavailable: {turn.id}"
                )
            response_ref = turn.response_payload_ref
        else:
            raise ValueError(f"unsupported context mode: {current.context_mode}")
        refs.append(response_ref)
    if not found:
        raise ValueError(f"Turn is not part of Session: {current.id}")
    return tuple(refs)


async def _snapshot_body(
    parameters: Mapping[str, object],
    snapshot: PayloadRef,
    payloads,
) -> PreparedBody:
    encoded = json.dumps(
        dict(parameters), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = b"{" if encoded == b"{}" else encoded[:-1] + b","
    value, = await payloads.materialize_many((snapshot,))
    if len(value) < 2 or value[:1] != b"{" or value[-1:] != b"}":
        raise ValueError("snapshot payload must be a JSON object")
    inner = memoryview(value)[1:-1]
    return PreparedBody(
        (prefix, inner, b"}"),
        len(prefix) + len(inner) + 1,
    )


async def _request_body(
    parameters: Mapping[str, object],
    refs: tuple[PayloadRef, ...],
    payloads,
) -> PreparedBody:
    encoded = json.dumps(
        dict(parameters),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = (
        b'{"messages":['
        if encoded == b"{}"
        else encoded[:-1] + b',"messages":['
    )
    suffix = b"]}"
    values = await payloads.materialize_many(refs)
    segments: list[bytes | memoryview] = [prefix]
    for index, value in enumerate(values):
        if index:
            segments.append(b",")
        segments.append(value)
    segments.append(suffix)
    return PreparedBody(
        tuple(segments),
        sum(len(segment) for segment in segments),
    )


def _record_usage(turn: Turn, usage: Mapping[str, object]) -> None:
    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(name)
        if isinstance(value, int) and not isinstance(value, bool):
            turn.usage[name] = value
    details = usage.get("prompt_tokens_details")
    if isinstance(details, Mapping):
        cached = details.get("cached_tokens")
        if isinstance(cached, int) and not isinstance(cached, bool):
            turn.usage["cached_tokens"] = cached


__all__ = ["OpenAIChatRuntime"]
