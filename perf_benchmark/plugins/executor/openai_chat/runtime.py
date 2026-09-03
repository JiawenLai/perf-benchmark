from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
import json
import hashlib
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
from perf_benchmark.pipeline.payloads import BlobStore, PayloadRef
from perf_benchmark.plugins.executor.openai_chat.response import (
    StreamDecoderPool,
    consume,
)
from perf_benchmark.runtime.http import HttpTransport, PreparedBody
from perf_benchmark.pipeline.resources import finish_task, own
from perf_benchmark.plugins.executor.openai_chat.content import message_segments

_MAX_INLINE_PARAMETERS_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class _PreparedRequest:
    url: str
    headers: dict[str, str]
    body: PreparedBody


class OpenAIChatRuntime:
    def __init__(self, settings: dict[str, Any], concurrency: int) -> None:
        if not settings.get("base_url") or not settings.get("model"):
            raise ValueError("base_url and model are required")
        if concurrency <= 0:
            raise ValueError("executor concurrency must be positive")
        self.stream = bool(settings.get("stream", True))
        self.url = f"{str(settings['base_url']).rstrip('/')}/v1/chat/completions"
        self.model = str(settings["model"])
        defaults = settings.get("request_defaults", {})
        headers = settings.get("headers", {})
        if not isinstance(defaults, dict) or not isinstance(headers, dict):
            raise TypeError("request_defaults and headers must be objects")
        if "messages" in defaults:
            raise ValueError("request_defaults must not contain messages")
        if "max_completion_tokens" in defaults:
            raise ValueError("use requested_output_tokens or request_defaults.max_tokens")
        self.defaults = dict(defaults)
        self.headers = {str(key): str(value) for key, value in headers.items()}
        self.api_key = os.getenv(str(settings.get("api_key_env", "PERF_TARGET_API_KEY")))
        self.transport = HttpTransport(float(settings.get("timeout_seconds", 300.0)))
        self.concurrency = concurrency
        self.decoder: StreamDecoderPool | None = None
        self._preparations: set[asyncio.Task] = set()
        self._prepared_bodies: dict[int, PreparedBody] = {}
        self._close_task: asyncio.Task | None = None

    async def prepare(self, run: Run, ctx: TrialContext) -> None:
        del run, ctx
        if self.decoder is None:
            self.decoder = StreamDecoderPool(self.concurrency)
        await self.transport.prepare()

    async def prepare_turn(
        self,
        session: Session,
        turn: Turn,
        live_history: Mapping[str, bytes],
        ctx: TrialContext,
    ) -> _PreparedRequest:
        if self._close_task is not None:
            raise RuntimeError("OpenAI runtime is closed")
        if turn.input_kind != "chat":
            raise TypeError(f"openai-chat requires chat input, got {turn.input_kind}")
        max_tokens = turn.requested_output_tokens
        if max_tokens is None:
            max_tokens = self.defaults.get("max_tokens")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens <= 0:
            raise ValueError(f"{turn.id}: requested_output_tokens or request_defaults.max_tokens required")
        turn.requested_output_tokens = max_tokens
        stream_options = self.defaults.get("stream_options", {})
        if not isinstance(stream_options, dict):
            raise TypeError("request_defaults.stream_options must be an object")
        parameters = {
            **self.defaults,
            "model": self.model,
            "max_tokens": max_tokens,
            "stream": self.stream,
        }
        fixed_output = turn.metadata.get("dataset_output_policy") == "fixed"
        natural_output = turn.metadata.get("dataset_output_policy") == "natural"
        if natural_output and parameters.get("ignore_eos") is True:
            raise ValueError("natural output conflicts with ignore_eos")
        if fixed_output:
            if any(parameters.get(key) for key in ("stop", "stop_token_ids")) or parameters.get("ignore_eos") is False:
                raise ValueError("fixed output conflicts with explicit stop conditions")
            parameters["ignore_eos"] = True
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
            raise TypeError("request.before_send requires url, headers and parameters")
        if "messages" in parameters_value:
            raise ValueError("request parameters must not contain messages")
        if "max_completion_tokens" in parameters_value:
            raise ValueError("request parameters must use max_tokens for the output target")
        effective_output = parameters_value.get("max_tokens")
        if isinstance(effective_output, bool) or not isinstance(effective_output, int) or effective_output <= 0:
            raise ValueError("request max_tokens must be a positive integer")
        if fixed_output and (
            parameters_value.get("max_tokens") != max_tokens
            or parameters_value.get("ignore_eos") is not True
            or any(parameters_value.get(key) for key in ("stop", "stop_token_ids"))
        ):
            raise ValueError("request hook changed the fixed output contract")
        if natural_output and parameters_value.get("ignore_eos") is True:
            raise ValueError("request hook changed the natural output contract")
        turn.requested_output_tokens = effective_output
        turn.metadata["execution_fingerprint"] = hashlib.sha256(json.dumps(
            [url, {key: value for key, value in parameters_value.items() if key != "max_tokens"}],
            sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest()
        if self._close_task is not None:
            raise RuntimeError("OpenAI runtime is closed")
        headers = {str(key): str(value) for key, value in headers_value.items()}
        task = asyncio.create_task(
            self._prepare_body(
                session, turn, dict(live_history), ctx.payloads,
                dict(parameters_value), url, headers,
            )
        )
        self._preparations.add(task)
        task.add_done_callback(self._preparation_finished)
        return await asyncio.shield(task)

    def _preparation_finished(self, task) -> None:
        self._preparations.discard(task)
        if not task.cancelled():
            task.exception()

    async def _prepare_body(self, session, turn, history, payloads, parameters, url, headers):
        body = await asyncio.to_thread(_build_body, parameters, session, turn, history, payloads)
        self._prepared_bodies[id(body)] = body
        return _PreparedRequest(
            url=url,
            headers=headers,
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
        turn.measurements.request.response_mode = "stream" if self.stream else "non_stream"
        request = None
        try:
            request = self.transport.post(
                prepared.url,
                body=prepared.body,
                headers=prepared.headers,
            )
            async with request as response:
                self._started(turn, response.request_started_ns)
                turn.measurements.request.http_status = response.status
                if response.status >= 400:
                    raise RuntimeError(f"HTTP {response.status}: upstream request rejected")
                retain_output = turn.context_mode == "live" and session.turns[-1] is not turn
                continuation, output_chars, response_completed_ns = await consume(
                    response,
                    turn,
                    ctx,
                    self._decoder(),
                    retain_output=retain_output,
                    mode="sse" if self.stream else "json",
                )
        except asyncio.CancelledError:
            self._started_if_available(turn, request)
            self._completed(turn)
            await self._emit_observations(turn, ctx, session.id)
            await ctx.events.emit(
                REQUEST_CANCELLED,
                stage="executor",
                session_id=session.id,
                turn_id=turn.id,
                at_ns=turn.measurements.request.response_completed_ns,
            )
            raise
        except Exception as exc:
            self._started_if_available(turn, request)
            self._completed(turn)
            await self._emit_observations(turn, ctx, session.id)
            await ctx.events.emit(
                REQUEST_FAILED,
                stage="executor",
                session_id=session.id,
                turn_id=turn.id,
                at_ns=turn.measurements.request.response_completed_ns,
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        finally:
            self._release_prepared(prepared)
        self._completed(turn, at_ns=response_completed_ns)
        await self._emit_observations(turn, ctx, session.id)
        await ctx.events.emit(
            REQUEST_COMPLETED,
            stage="executor",
            session_id=session.id,
            turn_id=turn.id,
            at_ns=turn.measurements.request.response_completed_ns,
            data={"http_status": turn.measurements.request.http_status},
        )
        return TurnExecutionResult(continuation, output_chars)

    @staticmethod
    def _started(
        turn: Turn,
        started_ns: int,
    ) -> None:
        if turn.measurements.request.started_ns is not None:
            return
        turn.measurements.request.started_ns = started_ns

    @staticmethod
    def _started_if_available(
        turn: Turn,
        request,
    ) -> None:
        if request is None:
            return
        started_ns = request.request_started_ns
        if started_ns is not None:
            OpenAIChatRuntime._started(turn, started_ns)

    @staticmethod
    def _completed(
        turn: Turn,
        at_ns: int | None = None,
    ) -> None:
        completed_ns = at_ns if at_ns is not None else perf_counter_ns()
        turn.measurements.request.response_completed_ns = completed_ns

    @staticmethod
    async def _emit_observations(
        turn: Turn,
        ctx: TrialContext,
        session_id: str,
    ) -> None:
        request = turn.measurements.request
        if request.started_ns is not None:
            await ctx.events.emit(
                REQUEST_STARTED,
                stage="executor",
                session_id=session_id,
                turn_id=turn.id,
                at_ns=request.started_ns,
            )
        if request.first_output_ns is not None:
            await ctx.events.emit(
                REQUEST_FIRST_OUTPUT,
                stage="executor",
                session_id=session_id,
                turn_id=turn.id,
                at_ns=request.first_output_ns,
            )
        if turn.usage:
            await ctx.events.emit(
                USAGE_RECEIVED,
                stage="executor",
                session_id=session_id,
                turn_id=turn.id,
                at_ns=request.response_completed_ns,
                data=dict(turn.usage),
            )

    def _release_prepared(self, prepared) -> None:
        prepared.body.release()
        self._prepared_bodies.pop(id(prepared.body), None)

    async def close(self) -> None:
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await finish_task(self._close_task)

    async def _close(self) -> None:
        # Preparation threads must finish before their mmap views can be released.
        pending = tuple(self._preparations)
        outcomes = await asyncio.gather(*pending, return_exceptions=True)
        try:
            async with AsyncExitStack() as resources:
                if self.decoder is not None:
                    own(resources, self.decoder.close)
                own(resources, self.transport.close)
                for outcome in outcomes:
                    if isinstance(outcome, BaseException):
                        raise outcome
        finally:
            self.decoder = None
            for body in self._prepared_bodies.values():
                body.release()
            self._prepared_bodies.clear()

    def _decoder(self) -> StreamDecoderPool:
        if self.decoder is None:
            raise RuntimeError("OpenAI runtime is not prepared")
        return self.decoder


def _snapshot_body(
    parameters: Mapping[str, object],
    snapshot: PayloadRef,
    payloads: BlobStore,
) -> PreparedBody:
    encoded = json.dumps(dict(parameters), ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = b"{" if encoded == b"{}" else encoded[:-1] + b","
    value = payloads.view(snapshot)
    try:
        if len(value) < 2 or value[0] != ord("{") or value[-1] != ord("}"):
            raise ValueError("snapshot payload must be a JSON object")
        inner = value[1:-1]
        return PreparedBody(
            (prefix, inner, b"}"),
            len(prefix) + len(inner) + 1,
        )
    finally:
        value.release()


def _build_body(parameters, session, turn, history, payloads) -> PreparedBody:
    if turn.context_mode == "snapshot":
        return _snapshot_body(parameters, turn.request_payload_ref, payloads)
    messages = message_segments(session, turn, history, payloads)
    try:
        return _request_body(parameters, messages)
    except BaseException:
        for value in messages:
            if isinstance(value, memoryview):
                value.release()
        raise


def _request_body(
    parameters: Mapping[str, object],
    messages: tuple[bytes | memoryview, ...],
) -> PreparedBody:
    encoded = json.dumps(
        dict(parameters),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > _MAX_INLINE_PARAMETERS_BYTES:
        raise ValueError("inline request parameters exceed 64 KiB")
    prefix = b'{"messages":[' if encoded == b"{}" else encoded[:-1] + b',"messages":['
    suffix = b"]}"
    segments: list[bytes | memoryview] = [prefix]
    for index, value in enumerate(messages):
        if index:
            segments.append(b",")
        segments.append(value)
    segments.append(suffix)
    return PreparedBody(
        tuple(segments),
        sum(len(segment) for segment in segments),
    )


__all__ = ["OpenAIChatRuntime"]
