"""vLLM renders the exact Chat request before we take its raw token prefix."""

import asyncio
from contextlib import asynccontextmanager

import aiohttp
import orjson

from perf_benchmark.pipeline.resources import finish_task
from perf_benchmark.runtime.http.rust_executor import RustHttpExecutorRuntime
from perf_benchmark.runtime.http.snapshot_http import snapshot_request


async def _copy_body(spec):
    body = await spec.build_body(spec)
    try:
        return b"".join(body.segments), body.content_type
    finally:
        body.release()


def _validate_text_request(data):
    document = orjson.loads(data)
    if any(document.get(key) is not None for key in ("prompt_embeds", "kv_transfer_params")):
        raise ValueError("Chat prefix warmup: prompt embeddings and KV transfer are unsupported")
    for message in document["messages"]:
        content = message.get("content")
        if content is None or isinstance(content, str):
            continue
        if not isinstance(content, list) or any(
                not isinstance(part, dict) or part.get("type") not in ("text", "refusal") for part in content):
            raise ValueError("Chat prefix warmup: requires text message content")


@asynccontextmanager
async def chat_prefix_renderer(executor, trial, tokens):
    settings = executor.settings_for_trial(trial)
    connector = aiohttp.TCPConnector(ssl=settings["verify_ssl"])
    async with aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar()) as client:
        async def render(value):
            if value.turn.extra_headers_payload_ref is not None:
                raise ValueError("Chat prefix warmup: per-record headers are unsupported")
            spec = executor.build_request(value, settings)
            # Structured Chat bodies may still be reading the mmap on a worker after cancellation.
            data, content_type = await finish_task(asyncio.create_task(_copy_body(spec)))
            _validate_text_request(data)
            headers = {"Content-Type": content_type, **spec.headers}
            async with client.post(spec.url.rstrip("/") + "/render", data=data, headers=headers,
                                   allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError(f"Chat prefix warmup: render HTTP {response.status}")
                try:
                    document = await response.json(loads=orjson.loads)
                except (aiohttp.ContentTypeError, ValueError):
                    raise ValueError("Chat prefix warmup: invalid render response") from None
            if not isinstance(document, dict):
                raise ValueError("Chat prefix warmup: invalid render response")
            if document.get("features") is not None:
                raise ValueError("Chat prefix warmup: multimodal rendering is unsupported")
            if (document.get("model") != settings["model"]
                    or document.get("cache_salt") != spec.parameters["cache_salt"]):
                raise ValueError("Chat prefix warmup: render changed model or cache identity")
            ids = document.get("token_ids")
            if not isinstance(ids, list) or not ids or any(type(item) is not int or item < 0 for item in ids):
                raise ValueError("Chat prefix warmup: invalid rendered token IDs")
            return orjson.dumps({"prompt": ids[:tokens]}) if tokens < len(ids) else None

        yield render


class ChatPrefixRequests:
    def __init__(self, executor):
        self.executor = executor

    def build_request(self, value, settings):
        parameters = {
            "model": settings["model"],
            "cache_salt": self.executor.cache_salt(value, settings),
            "max_tokens": 1,
            "stream": False,
            "ignore_eos": True,
            "add_special_tokens": False,
        }
        return snapshot_request(
            value, settings, path="/v1/completions", parameters=parameters, input_kind="completion",
            headers=self.executor.request_headers(settings, value), expectations={"output_tokens": 1},
        )


def chat_prefix_runtime(executor, trial, ctx):
    settings = executor.settings_for_trial(trial)
    settings["request_parameters"] = {}
    return RustHttpExecutorRuntime(ChatPrefixRequests(executor), settings, ctx.cancellation, "openai-completions")
