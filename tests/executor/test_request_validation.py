"""Reject invalid configuration and payloads before creating native execution resources."""
import json

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.pipeline.contracts.executor import AttemptInput, ExecutorTrial
from perf_benchmark.plugins.executor import (
    openai_chat, openai_completions, openai_embeddings, openai_responses, rerank,
)

PROTOCOLS = [
    (openai_chat, openai_chat.OpenAIChatExecutor, 'chat'),
    (openai_completions, openai_completions.OpenAICompletionsExecutor, 'completion'),
    (openai_embeddings, openai_embeddings.EmbeddingsExecutor, 'embedding'),
    (openai_responses, openai_responses.ResponsesExecutor, 'responses'),
    (rerank, rerank.RerankExecutor, 'rerank'),
]
BASE = {'base_url': 'http://localhost:8000', 'model': 'target'}


@pytest.mark.parametrize('protocol,cls,kind', PROTOCOLS, ids=[p[2] for p in PROTOCOLS])
@pytest.mark.parametrize('change', [
    {'unknown': True}, {'base_url': ''}, {'model': ''}, {'base_url': 'file:///tmp/model'},
    {'connection_scope': 'shared'}, {'verify_ssl': 'false'}, {'timeout_seconds': 0},
    {'headers': []}, {'api_key_env': ''}, {'request_defaults': []},
])
def test_invalid_settings_fail_before_runtime(protocol, cls, kind, change):
    with pytest.raises((TypeError, ValueError)):
        protocol.validate({**BASE, **change})


@pytest.mark.parametrize('protocol,cls,kind', PROTOCOLS[1:], ids=[p[2] for p in PROTOCOLS[1:]])
@pytest.mark.parametrize('change', [
    {'base_url': 'http://user:secret@localhost'}, {'base_url': 'http://localhost?secret=x'},
    {'headers': {'bad': 1}},
])
def test_snapshot_settings_reject_url_credentials_and_nonstring_headers(protocol, cls, kind, change):
    with pytest.raises(ValueError):
        protocol.validate({**BASE, **change})


@pytest.mark.parametrize('protocol,change', [
    (openai_chat, {'endpoint': ''}), (openai_chat, {'stream': 1}),
    (openai_completions, {'stream': 1}), (openai_responses, {'stream': 1}),
    (openai_completions, {'request_defaults': {'max_tokens': 0}}),
    (openai_completions, {'request_defaults': {'temperature': -1}}),
    (openai_embeddings, {'request_defaults': {'dimensions': 0}}),
    (openai_embeddings, {'request_defaults': {'encoding_format': 'base64'}}),
    (openai_responses, {'request_defaults': {'max_output_tokens': 0}}),
    (openai_responses, {'request_defaults': {'temperature': -1}}),
    (openai_responses, {'request_defaults': {'parallel_tool_calls': 1}}),
    (openai_responses, {'request_defaults': {'tool_choice': 'unknown'}}),
    (openai_responses, {'request_defaults': {'store': True}}),
    (rerank, {'request_defaults': {'top_n': 0}}),
    (rerank, {'request_defaults': {'return_documents': True}}),
])
def test_protocol_parameters_keep_their_owned_fields_and_types(protocol, change):
    with pytest.raises((TypeError, ValueError)):
        protocol.validate({**BASE, **change})


@pytest.mark.parametrize('protocol,cls,kind', PROTOCOLS[1:], ids=[p[2] for p in PROTOCOLS[1:]])
@pytest.mark.parametrize('fault', ['wrong_kind', 'non_object', 'oversized_parameters', 'auth'])
async def test_snapshot_preparation_contracts_and_auth(protocol, cls, kind, fault, trial_context, monkeypatch):
    ctx = trial_context('executor')
    payload = b'[]' if fault == 'non_object' else b'{"input":"x","prompt":"sample"}'
    turn = Turn(id='turn', input_kind='chat' if fault == 'wrong_kind' else kind,
                request_payload_ref=ctx.payloads.append(payload), requested_output_tokens=2,
                profile=RequestProfile(input_items=2))
    session = Session(turns=[turn])
    ctx.payloads.seal()
    monkeypatch.setenv('PERF_TARGET_API_KEY', 'test-secret')
    instance = cls(protocol.validate(BASE))
    runtime = await instance.create_runtime(ExecutorTrial('trial'), ctx)
    value = AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads)
    try:
        if fault == 'oversized_parameters':
            build = instance.build_request
            def oversized(*args):
                spec = build(*args)
                spec.parameters['test_padding'] = 'x' * 65536
                return spec
            instance.build_request = oversized
        if fault == 'auth':
            prepared = await runtime.prepare_attempt(value)
            assert prepared.spec.headers['Authorization'] == 'Bearer test-secret'
            assert json.loads(b''.join(prepared.body.segments))['model'] == 'target'
        else:
            with pytest.raises(ValueError, match='snapshot|JSON object|64 KiB'):
                await runtime.prepare_attempt(value)
        assert runtime.native is None
    finally:
        await runtime.close()
        await ctx.events.close()


async def test_rerank_top_n_cannot_exceed_input(trial_context):
    ctx = trial_context('executor')
    turn = Turn(request_payload_ref=ctx.payloads.append(b'{}'), input_kind='rerank', profile=RequestProfile(input_items=1))
    instance = rerank.RerankExecutor(rerank.validate({**BASE, 'request_defaults': {'top_n': 2}}))
    value = AttemptInput.capture(Session(turns=[turn]), turn, {}, attempt=1, payloads=ctx.payloads)
    with pytest.raises(ValueError, match='exceeds document count'):
        instance.build_request(value, instance.settings)
    await ctx.events.close()
