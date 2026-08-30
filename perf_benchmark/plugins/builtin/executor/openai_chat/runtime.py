from __future__ import annotations

import asyncio
import os
from time import perf_counter_ns
from typing import Any, Mapping

from perf_benchmark.core.lifecycle import (
    REQUEST_BEFORE_SEND,
    REQUEST_CANCELLED,
    REQUEST_COMPLETED,
    REQUEST_FAILED,
    REQUEST_FIRST_OUTPUT,
    REQUEST_STARTED,
)
from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.context import TrialContext
from perf_benchmark.plugins.builtin.executor.openai_chat.sse import consume
from perf_benchmark.runtime.http import HttpTransport


class OpenAIChatRuntime:
    def __init__(self, settings: dict[str, Any]) -> None:
        if not settings.get("base_url") or not settings.get("model"):
            raise ValueError("base_url and model are required")
        self.url = (
            f"{str(settings['base_url']).rstrip('/')}/v1/chat/completions"
        )
        self.model = str(settings["model"])
        self.stream = bool(settings.get("stream", True))
        defaults = settings.get("request_defaults", {})
        headers = settings.get("headers", {})
        if not isinstance(defaults, dict) or not isinstance(headers, dict):
            raise TypeError("request_defaults and headers must be objects")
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

    async def prepare(self, run: Run, ctx: TrialContext) -> None:
        del run, ctx
        await self.transport.prepare()

    async def execute_turn(
        self,
        session: Session,
        turn: Turn,
        ctx: TrialContext,
    ) -> list[dict]:
        max_tokens = turn.reference_output_tokens
        if not isinstance(max_tokens, int) or max_tokens <= 0:
            raise ValueError(
                f"{turn.id}: reference_output_tokens must be positive"
            )
        body = {
            **self.defaults,
            "model": self.model,
            "messages": self._messages(session, turn),
            "max_tokens": max_tokens,
            "stream": self.stream,
        }
        if self.stream:
            stream_options = self.defaults.get("stream_options", {})
            if not isinstance(stream_options, dict):
                raise TypeError(
                    "request_defaults.stream_options must be an object"
                )
            body["stream_options"] = {
                **stream_options,
                "include_usage": True,
            }
        headers = dict(self.headers)
        if self.api_key:
            headers.setdefault("Authorization", f"Bearer {self.api_key}")
        request = await ctx.events.intercept(
            REQUEST_BEFORE_SEND,
            {"url": self.url, "headers": headers, "body": body},
            stage="executor",
            session_id=session.id,
            turn_id=turn.id,
        )
        if not isinstance(request, Mapping):
            raise TypeError("request.before_send must return a mapping")
        url = request.get("url")
        headers = request.get("headers")
        body = request.get("body")
        if (
            not isinstance(url, str)
            or not isinstance(headers, Mapping)
            or not isinstance(body, Mapping)
        ):
            raise TypeError(
                "request.before_send payload requires url, headers and body"
            )
        started_ns = perf_counter_ns()
        turn.measurements["request_started_ns"] = started_ns
        await ctx.record(
            "request.started",
            at_ns=started_ns,
            session_id=session.id,
            turn_id=turn.id,
        )
        await ctx.events.emit(
            REQUEST_STARTED,
            stage="executor",
            session_id=session.id,
            turn_id=turn.id,
            at_ns=started_ns,
        )
        try:
            async with self.transport.post(
                url, body=body, headers=headers
            ) as response:
                turn.measurements["http_status"] = response.status
                if response.status >= 400:
                    raise RuntimeError(
                        f"HTTP {response.status}: "
                        f"{(await response.text())[:500]}"
                    )
                if self.stream:
                    messages = await consume(
                        response, turn, ctx, session_id=session.id
                    )
                else:
                    payload, observed_ns = await response.json_received()
                    messages = self._non_stream(payload, turn)
                    turn.measurements["first_output_ns"] = observed_ns
                    turn.measurements["chunk_count"] = 1
                    await ctx.record(
                        "stream.chunk",
                        at_ns=observed_ns,
                        session_id=session.id,
                        turn_id=turn.id,
                        data={
                            "output_chars": len(
                                str(messages[0].get("content", ""))
                            )
                        },
                    )
                    await ctx.events.emit(
                        REQUEST_FIRST_OUTPUT,
                        stage="executor",
                        session_id=session.id,
                        turn_id=turn.id,
                        at_ns=observed_ns,
                    )
        except asyncio.CancelledError:
            finished_ns = perf_counter_ns()
            turn.measurements["request_finished_ns"] = finished_ns
            await ctx.record(
                "request.finished",
                at_ns=finished_ns,
                session_id=session.id,
                turn_id=turn.id,
                data={"status": "cancelled"},
            )
            await ctx.events.emit(
                REQUEST_CANCELLED,
                stage="executor",
                session_id=session.id,
                turn_id=turn.id,
                at_ns=finished_ns,
            )
            raise
        except Exception as exc:
            finished_ns = perf_counter_ns()
            turn.measurements["request_finished_ns"] = finished_ns
            await ctx.record(
                "request.finished",
                at_ns=finished_ns,
                session_id=session.id,
                turn_id=turn.id,
                data={"status": "failed"},
            )
            await ctx.events.emit(
                REQUEST_FAILED,
                stage="executor",
                session_id=session.id,
                turn_id=turn.id,
                at_ns=finished_ns,
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        finished_ns = perf_counter_ns()
        turn.measurements["request_finished_ns"] = finished_ns
        await ctx.record(
            "request.finished",
            at_ns=finished_ns,
            session_id=session.id,
            turn_id=turn.id,
            data={"status": "succeeded"},
        )
        await ctx.events.emit(
            REQUEST_COMPLETED,
            stage="executor",
            session_id=session.id,
            turn_id=turn.id,
            at_ns=finished_ns,
            data={"http_status": turn.measurements["http_status"]},
        )
        return messages

    @staticmethod
    def _non_stream(payload: Any, turn: Turn) -> list[dict]:
        if not isinstance(payload, dict):
            raise TypeError("OpenAI response must be an object")
        choices = payload.get("choices")
        if (
            not isinstance(choices, list)
            or not choices
            or not isinstance(choices[0], dict)
        ):
            raise RuntimeError("OpenAI response has no choices")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise RuntimeError("OpenAI response has no message")
        _record_usage(turn, payload.get("usage"))
        return [dict(message)]

    @staticmethod
    def _messages(
        session: Session,
        current: Turn,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        for turn in session.turns:
            if turn is current:
                messages.extend(
                    dict(message) for message in turn.request_messages
                )
                break
            if turn.status == "succeeded":
                messages.extend(
                    dict(message) for message in turn.request_messages
                )
                messages.extend(
                    dict(message) for message in turn.response_messages
                )
        if not messages:
            raise TypeError("Turn request messages must not be empty")
        return messages

    async def close(self) -> None:
        await self.transport.close()


def _record_usage(turn: Turn, usage: Any) -> None:
    if not isinstance(usage, dict):
        return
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


__all__ = ["OpenAIChatRuntime"]
