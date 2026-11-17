"""Preparation and formal requests use the same configured service and salt."""

from dataclasses import replace
import json

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor import openai_chat, openai_completions, openai_responses


@pytest.mark.parametrize("module,cls,kind,path,payload", [
    (openai_chat, openai_chat.OpenAIChatExecutor, "chat", "/v1/chat/completions",
     {"messages": [{"role": "user", "content": "full first turn"}]}),
    (openai_completions, openai_completions.OpenAICompletionsExecutor, "completion", "/v1/completions",
     {"prompt": [11, 12, 13, 14]}),
    (openai_responses, openai_responses.ResponsesExecutor, "responses", "/v1/responses",
     {"input": "full first turn", "max_output_tokens": 7}),
])
async def test_preparation_and_formal_share_configured_endpoint_and_salt(
    stage_context, module, cls, kind, path, payload,
):
    base_url = "http://127.0.0.1:1/gateway"
    plugin = cls(module.validate({"base_url": base_url, "model": "model", "cache_isolation": "salt",
                                  "extra_headers": {"X-Custom": "preserved"}}))
    store = BlobStore()
    try:
        turn = Turn(store.append(json.dumps(payload).encode()), id="turn", input_kind=kind,
                    requested_output_tokens=7)
        session = Session([turn], id="session", metadata={"cycle": 0})
        session.link()
        store.seal()
        value = AttemptInput.capture(session, turn, {}, attempt=1, payloads=store)
        bodies = []
        for domain in ("formal", "service_warmup", "formal"):
            runtime = await plugin.create_runtime(ExecutorTrial("trial", {"temperature": 0.3}),
                                                  stage_context("executor"))
            try:
                await runtime.prepare()
                prepared = await runtime.prepare_attempt(replace(value, cache_domain=domain))
                try:
                    assert prepared.spec.url == base_url + path
                    assert prepared.spec.headers["X-Custom"] == "preserved"
                    bodies.append(json.loads(b"".join(prepared.body.segments)))
                finally:
                    settlement = await runtime.release(prepared)
                    if settlement is not None:
                        await settlement
            finally:
                await runtime.close()
        assert bodies[0] == bodies[2]
        assert bodies[0]["cache_salt"] != bodies[1]["cache_salt"]
        assert plugin.settings["base_url"] == base_url
    finally:
        store.close()
