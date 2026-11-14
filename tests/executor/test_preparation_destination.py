"""Preparation routing keeps one Executor's formal request and cache identity."""

import json

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor import openai_chat, openai_completions, openai_responses


CASES = (
    (openai_chat, openai_chat.OpenAIChatExecutor, "chat", "/v1/chat/completions",
     {"messages": [{"role": "user", "content": "full first turn"}]}),
    (openai_completions, openai_completions.OpenAICompletionsExecutor, "completion", "/v1/completions",
     {"prompt": [11, 12, 13, 14]}),
    (openai_responses, openai_responses.ResponsesExecutor, "responses", "/v1/responses",
     {"input": "full first turn", "max_output_tokens": 7}),
)


@pytest.mark.parametrize("module,cls,kind,path,payload", CASES)
async def test_preparation_destinations_preserve_formal_body_salt_and_settings(
    stage_context, module, cls, kind, path, payload,
):
    default = "http://127.0.0.1:1/gateway"
    plugin = cls(module.validate({"base_url": default, "model": "model", "cache_isolation": "salt",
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
        for destination in ("http://127.0.0.1:2/rank-a/", "https://localhost:8443/rank-b", None):
            trial = ExecutorTrial("trial", {"temperature": 0.3}, preparation_base_url=destination)
            runtime = await plugin.create_runtime(trial, stage_context("executor"))
            try:
                await runtime.prepare()
                prepared = await runtime.prepare_attempt(value)
                try:
                    assert prepared.spec.url == (destination or default).rstrip("/") + path
                    assert prepared.spec.headers["X-Custom"] == "preserved"
                    bodies.append(json.loads(b"".join(prepared.body.segments)))
                finally:
                    settlement = await runtime.release(prepared)
                    if settlement is not None:
                        await settlement
            finally:
                await runtime.close()
        assert bodies[0] == bodies[1] == bodies[2]
        assert bodies[0]["cache_salt"]
        assert "preparation_base_url" not in bodies[0]
        assert plugin.settings["base_url"] == default
        assert plugin.settings_for_trial(ExecutorTrial("trial"))["base_url"] == default
    finally:
        store.close()


@pytest.mark.parametrize("destination", [
    "", True, [], 3, "localhost:8000", "/rank", "ftp://localhost", "http://",
    "http://user:secret@localhost", "http://@localhost", "http://localhost?token=secret",
    "http://localhost?", "http://localhost#", "http://localhost#rank", "http://local host",
    " http://localhost", "http://localhost/\n", "http://localhost/\x00", "http://localhost:abc",
    "http://localhost:65536", "http://localhost:0", "http://localhost:", "http://[::1",
    "http://localhost\\elsewhere",
])
def test_invalid_preparation_destination_is_rejected_without_echoing_value(destination):
    with pytest.raises(ValueError, match="preparation_base_url") as failure:
        ExecutorTrial("trial", preparation_base_url=destination)
    assert "secret" not in str(failure.value)


@pytest.mark.parametrize("destination", [None, "http://localhost", "https://localhost:8443/rank",
                                           "http://[::1]:8000/rank/"])
def test_valid_preparation_destination_is_immutable_and_separate_from_request_parameters(destination):
    trial = ExecutorTrial("trial", preparation_base_url=destination)
    assert trial.preparation_base_url == destination
    assert dict(trial.request_parameters) == {}
    assert dict(trial.metadata) == {}
