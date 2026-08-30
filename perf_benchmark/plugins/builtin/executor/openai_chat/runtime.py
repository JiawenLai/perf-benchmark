from __future__ import annotations

import asyncio
import logging
import os
from time import perf_counter_ns
from typing import Any, Mapping

import aiohttp

from perf_benchmark.core.lifecycle import (
    REQUEST_BEFORE_SEND,
    REQUEST_CANCELLED,
    REQUEST_COMPLETED,
    REQUEST_FAILED,
    REQUEST_STARTED,
)
from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.context import RunContext
from perf_benchmark.plugins.builtin.executor.openai_chat.sse import consume

logger = logging.getLogger("perf_benchmark.executor.openai")


class OpenAIChatRuntime:
    def __init__(self, settings: dict[str, Any]) -> None:
        if not settings.get("base_url"):
            raise ValueError("base_url is required")
        if not settings.get("model"):
            raise ValueError("model is required")
        self.url = f"{str(settings['base_url']).rstrip('/')}/v1/chat/completions"
        self.model = str(settings["model"])
        defaults = settings.get("request_defaults", {})
        headers = settings.get("headers", {})
        if not isinstance(defaults, dict) or not isinstance(headers, dict):
            raise TypeError("request_defaults and headers must be objects")
        self.request_defaults = dict(defaults)
        self.headers = {str(key): str(value) for key, value in headers.items()}
        self.api_key = os.getenv(str(settings.get("api_key_env", "PERF_TARGET_API_KEY")))
        timeout = float(settings.get("timeout_seconds", 300.0))
        if timeout <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.session: aiohttp.ClientSession | None = None

    async def prepare(self, run: Run, ctx: RunContext) -> None:
        if self.session is None:
            self.session = aiohttp.ClientSession(timeout=self.timeout)
        logger.info("OpenAI runtime prepared run_id=%s url=%s model=%s", run.id, self.url, self.model)

    async def execute_turn(self, session: Session, turn: Turn, ctx: RunContext) -> dict:
        if self.session is None:
            raise RuntimeError("runtime must be prepared before execution")
        output_tokens = turn.metadata.get("reference_output_tokens")
        if not isinstance(output_tokens, int) or output_tokens <= 0:
            raise ValueError(f"{turn.id}: reference_output_tokens must be positive")
        stream_options = self.request_defaults.get("stream_options", {})
        if not isinstance(stream_options, dict):
            raise TypeError("request_defaults.stream_options must be an object")
        body = {
            **self.request_defaults,
            **turn.request,
            "model": self.model,
            "messages": self._messages(session, turn),
            "max_tokens": output_tokens,
            "stream": True,
            "stream_options": {**stream_options, "include_usage": True},
        }
        headers = dict(self.headers)
        if self.api_key:
            headers.setdefault("Authorization", f"Bearer {self.api_key}")
        request = await ctx.events.emit(
            REQUEST_BEFORE_SEND,
            {"url": self.url, "headers": headers, "body": body},
            stage="scheduler",
            session_id=session.id,
            turn_id=turn.id,
        )
        if not isinstance(request, Mapping):
            raise TypeError("request.before_send must return a mapping")
        url = request.get("url")
        headers = request.get("headers")
        body = request.get("body")
        if not isinstance(url, str) or not isinstance(headers, Mapping) or not isinstance(body, Mapping):
            raise TypeError("request.before_send payload requires url, headers and body")
        request_started_ns = perf_counter_ns()
        turn.measurements["request_sent_ns"] = request_started_ns
        await ctx.events.emit(
            REQUEST_STARTED,
            stage="scheduler",
            session_id=session.id,
            turn_id=turn.id,
            data={"model": self.model, "max_tokens": output_tokens},
            at_ns=request_started_ns,
        )
        logger.debug(
            "OpenAI request session_id=%s turn_id=%s model=%s messages=%d max_tokens=%d",
            session.id, turn.id, self.model, len(body.get("messages", [])), output_tokens,
        )
        try:
            async with self.session.post(url, json=dict(body), headers=dict(headers)) as response:
                turn.measurements["http_status"] = response.status
                if response.status >= 400:
                    response_body = await response.text()
                    raise RuntimeError(f"HTTP {response.status}: {response_body[:500]}")
                result = await consume(
                    response,
                    turn,
                    ctx,
                    session_id=session.id,
                    default_model=self.model,
                )
        except asyncio.CancelledError:
            await ctx.events.emit(
                REQUEST_CANCELLED,
                stage="scheduler",
                session_id=session.id,
                turn_id=turn.id,
            )
            raise
        except Exception as exc:
            await ctx.events.emit(
                REQUEST_FAILED,
                stage="scheduler",
                session_id=session.id,
                turn_id=turn.id,
                data={"error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        await ctx.events.emit(
            REQUEST_COMPLETED,
            stage="scheduler",
            session_id=session.id,
            turn_id=turn.id,
            data={"http_status": turn.measurements.get("http_status")},
        )
        return result

    @staticmethod
    def _messages(session: Session, current: Turn) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        for turn in session.turns:
            request_messages = turn.request.get("messages", [])
            if not isinstance(request_messages, list):
                raise TypeError(f"{turn.id}: messages must be a list")
            if turn is current:
                messages.extend(dict(message) for message in request_messages)
                break
            if turn.status != "succeeded":
                continue
            messages.extend(dict(message) for message in request_messages)
            choices = (turn.response or {}).get("choices", [])
            if (
                isinstance(choices, list)
                and choices
                and isinstance(choices[0], dict)
                and isinstance(choices[0].get("message"), dict)
            ):
                messages.append(dict(choices[0]["message"]))
        if not messages:
            raise TypeError("turn.request.messages must be a non-empty list")
        return messages

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()
            self.session = None
        logger.info("OpenAI runtime closed url=%s model=%s", self.url, self.model)


__all__ = ["OpenAIChatRuntime"]
