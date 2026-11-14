"""All HTTP protocols keep salt scope out of dataset payloads and persisted facts."""
import json

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor import (
    openai_chat, openai_completions, openai_responses, openai_embeddings, rerank,
)


CASES = (
    (openai_chat, openai_chat.OpenAIChatExecutor, "chat", {"messages": [{"role": "user", "content": "q"}]}),
    (openai_completions, openai_completions.OpenAICompletionsExecutor, "completion", {"prompt": "q"}),
    (openai_responses, openai_responses.ResponsesExecutor, "responses", {"input": "q"}),
    (openai_embeddings, openai_embeddings.EmbeddingsExecutor, "embedding", {"input": ["q"]}),
    (rerank, rerank.RerankExecutor, "rerank", {"query": "q", "documents": ["d"]}),
)


@pytest.mark.parametrize("module,cls,kind,payload", CASES)
async def test_explicit_cache_domain_preserves_trial_cycle_graph_boundaries(module, cls, kind, payload):
    options = {"base_url": "http://127.0.0.1:1", "model": "model", "cache_isolation": "salt"}
    if kind == "chat":
        options["max_tokens"] = 2
    plugin = cls(module.validate(options))
    payloads = BlobStore()
    ref = payloads.append(json.dumps(payload).encode())
    payloads.seal()
    profile = RequestProfile(input_items=1)

    async def request(trial_id, cycle, session_id, replay_id=None, *, expected_phase="formal",
                      attempt=1, **capture_kwargs):
        turn = Turn(ref, input_kind=kind, requested_output_tokens=2,
                    profile=profile, id="turn-fixture-36")
        metadata = {"warmup": session_id == "cache-preparation", "cycle": cycle}
        if replay_id is not None:
            metadata["replay_graph_id"] = replay_id
        session = Session(id=session_id, turns=[turn], metadata=metadata)
        session.link()
        settings = plugin.settings_for_trial(ExecutorTrial(trial_id))
        value = AttemptInput.capture(session, turn, {}, attempt=attempt, payloads=payloads, **capture_kwargs)
        spec = plugin.build_request(value, settings)
        body = await spec.build_body(spec)
        try:
            sent = json.loads(b"".join(body.segments))
        finally:
            body.release()
        assert spec.request_facts.metadata["cache_salt_applied"] is True
        assert spec.request_facts.metadata["cache_phase"] == expected_phase
        assert spec.request_facts.metadata["cache_cycle"] == cycle
        assert spec.request_facts.profile.cache_isolation == "salt_sent"
        return sent

    try:
        cache_preparation = await request("trial", 0, "cache-preparation", cache_domain="formal")
        warmup = await request("trial", 0, "service-preparation", cache_domain="service_warmup",
                               expected_phase="warmup")
        first = await request("trial", 0, "session-0")
        peer = await request("trial", 0, "session-1")
        retry = await request("trial", 0, "session-0", attempt=2)
        replay = await request("trial", 1, "session-2")
        other = await request("trial-2", 0, "session-0")
        assert len({warmup["cache_salt"], first["cache_salt"], replay["cache_salt"], other["cache_salt"]}) == 4
        assert first["cache_salt"] == cache_preparation["cache_salt"] == peer["cache_salt"] == retry["cache_salt"]
        tree = await request("trial", 0, "root", "graph-0")
        child = await request("trial", 1, "child", "graph-0")
        next_tree = await request("trial", 0, "root", "graph-1")
        assert tree["cache_salt"] == child["cache_salt"]
        assert len({first["cache_salt"], tree["cache_salt"], next_tree["cache_salt"]}) == 3
        assert payload == json.loads(bytes(payloads.view(ref)))
    finally:
        payloads.close()


@pytest.mark.parametrize("domain", ["warmup", True, None, []])
def test_attempt_capture_rejects_invalid_cache_domain(domain):
    payloads = BlobStore()
    try:
        turn = Turn(payloads.append(b'{"prompt":"q"}'), id="turn", input_kind="completion")
        session = Session(id="session", turns=[turn])
        session.link()
        with pytest.raises(ValueError, match="cache_domain"):
            AttemptInput.capture(session, turn, {}, attempt=1, payloads=payloads, cache_domain=domain)
    finally:
        payloads.close()


@pytest.mark.parametrize("module,cls,kind,payload", CASES)
@pytest.mark.parametrize("field", ["cache_salt", "cache_isolation"])
def test_cache_salt_cannot_be_supplied_as_request_parameter(module, cls, kind, payload, field):
    settings = {"base_url": "http://127.0.0.1:1", "model": "model",
                "extra_body": {field: "manual"}}
    with pytest.raises((ValueError, TypeError)):
        module.validate(settings)
    clean = {"base_url": "http://127.0.0.1:1", "model": "model"}
    plugin = cls(module.validate(clean))
    with pytest.raises((ValueError, TypeError)):
        plugin.settings_for_trial(ExecutorTrial("trial", {field: "manual"}))


@pytest.mark.parametrize("module,cls,kind,payload", CASES)
def test_removed_cache_salt_setting_is_unknown(module, cls, kind, payload):
    with pytest.raises(ValueError, match="unknown"):
        module.validate({"base_url": "http://127.0.0.1:1", "model": "model", "cache_salt_enabled": True})
