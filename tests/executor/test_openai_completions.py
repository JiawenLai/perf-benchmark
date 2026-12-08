import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark import _native
from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.contracts.executor import AttemptInput, AttemptPlan, ExecutorTrial
from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor import openai_chat
from perf_benchmark.plugins.executor.openai_completions import OpenAICompletionsExecutor, validate
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader
from perf_benchmark.runtime.attempt import AttemptSignal
from perf_benchmark.runtime.http.request import PreparedBody
from tests.runtime.native_support import request as native_request


@pytest.mark.parametrize('stream', [True, False])
@pytest.mark.parametrize('parameters, expected_budget, expected_ignore_eos', [
    ({}, 2, True),
    ({'max_tokens': None}, None, None),
    ({'max_tokens': 8}, 8, True),
    ({'ignore_eos': False}, 2, False),
])
async def test_completions_transmits_text_and_records_transport_facts(
    trial_context, stage_context, stream, parameters, expected_budget, expected_ignore_eos,
):
    received = []
    output_count = expected_budget if expected_ignore_eos else 1

    async def complete(request):
        body = await request.json()
        received.append(body)
        response = {'choices': [{'index': 0, 'text': '答案',
                                 'finish_reason': 'length' if expected_ignore_eos else 'stop'}],
                    'usage': {'prompt_tokens': 3, 'completion_tokens': output_count}}
        if not stream:
            return web.json_response(response)
        result = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await result.prepare(request)
        data = ('data: ' + json.dumps(response) + '\n\ndata: [DONE]\n\n').encode()
        for offset in range(0, len(data), 7):
            await result.write(data[offset:offset + 7])
        await result.write_eof()
        return result
    app = web.Application()
    app.router.add_post('/v1/completions', complete)
    async with TestServer(app) as server:
        plugin = OpenAICompletionsExecutor(validate({'base_url': str(server.make_url('')).rstrip('/'),
                                                    'model': 'target', 'stream': stream}))
        ctx = trial_context('executor')
        turn = Turn(id='t', request_payload_ref=ctx.payloads.append(b'{"prompt":"sample text"}'),
                    input_kind='completion', requested_output_tokens=2)
        session = Session(turns=[turn], id="session-fixture-39")
        session.link()
        ctx.payloads.seal()
        runtime = await plugin.create_runtime(ExecutorTrial('trial', parameters), stage_context('executor'))
        try:
            await runtime.prepare()
            prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
            assert isinstance(prepared.body, PreparedBody)
            assert any(isinstance(s, memoryview) for s in prepared.body.segments)
            result = await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
            assert result.status == 'succeeded'
            assert result.usage['completion_tokens'] == output_count
            assert result.request_facts.requested_output_tokens == expected_budget
            assert result.request.started_ns is not None
            assert result.request.response_mode == ('stream' if stream else 'non_stream')
            assert result.continuation_payload is None
            await runtime.release(prepared)
        finally:
            await runtime.close()
            ctx.payloads.close()
    assert received[0]['prompt'] == 'sample text'
    assert received[0]['max_tokens'] == expected_budget
    if expected_ignore_eos is None:
        assert 'ignore_eos' not in received[0]
    else:
        assert received[0]['ignore_eos'] is expected_ignore_eos
    assert 'messages' not in received[0]


async def test_completions_accepts_large_sse_event_and_reads_final_usage():
    text = "x" * (9 * 1024 * 1024)
    first = json.dumps({"choices": [{"index": 0, "text": text, "finish_reason": None}]}).encode()
    tail = (
        b'data: {"choices":[{"index":0,"text":"!","finish_reason":"length"}]}\n\n'
        b'data: {"choices":[],"usage":{"prompt_tokens":262144,"completion_tokens":1024}}\n\n'
        b"data: [DONE]\n\n"
    )

    async def complete(_):
        return web.Response(body=b"data: " + first + b"\n\n" + tail, content_type="text/event-stream")

    app = web.Application()
    app.router.add_post("/v1/completions", complete)
    async with TestServer(app) as server:
        native = _native.create_trial("openai-completions")
        try:
            result = await native_request(native, {
                "url": str(server.make_url("/v1/completions")),
                "stream": True,
                "timeout": 10.,
                "expectations": {"output_tokens": 1024},
            })
        finally:
            await native.close()
    assert result.status == "succeeded"
    assert result.finish_reason == "length"
    assert result.usage["completion_tokens"] == 1024
    assert [sample[1] for sample in result.samples] == [len(text), 1]


@pytest.mark.parametrize('defaults', [{'ignore_eos': None}, {'stop': ['end']}, {'n': 2},
                                      {'echo': True}, {'prompt': [1]}, {'stream_options': {'include_usage': False}}])
def test_completions_rejects_conflicting_output_contract(defaults):
    with pytest.raises(ValueError):
        _cache_prefix_plugin().settings_for_trial(ExecutorTrial('trial', defaults))


async def test_completions_sends_integer_prompt_array(trial_context, stage_context):
    received = []
    async def complete(request):
        received.append(await request.json())
        return web.json_response({'choices': [{'index': 0, 'text': 'ok', 'finish_reason': 'length'}],
                                  'usage': {'prompt_tokens': 3, 'completion_tokens': 2}})
    app = web.Application()
    app.router.add_post('/v1/completions', complete)
    parameters = {'temperature': 0}
    prompt = [11, 22, 33]
    async with TestServer(app) as server:
        plugin = OpenAICompletionsExecutor(validate({
            'base_url': str(server.make_url('')).rstrip('/'), 'model': 'target', 'stream': False,
            'cache_isolation': 'none',
        }))
        ctx = trial_context('executor')
        turn = Turn(id='t', request_payload_ref=ctx.payloads.append(b'{"prompt":[11,22,33]}'),
                    input_kind='completion', requested_output_tokens=2)
        session = Session(turns=[turn], id='session-token-ids')
        session.link()
        ctx.payloads.seal()
        runtime = await plugin.create_runtime(ExecutorTrial('trial', parameters), stage_context('executor'))
        try:
            await runtime.prepare()
            prepared = await runtime.prepare_attempt(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads))
            result = await runtime.execute_attempt(prepared, AttemptSignal(AttemptPlan()))
            assert result.status == 'succeeded'
            await runtime.release(prepared)
        finally:
            await runtime.close()
            ctx.payloads.close()
    assert received[0]['prompt'] == prompt
    assert all(type(item) is int for item in received[0]['prompt'])
    assert received[0]['temperature'] == 0
    assert 'messages' not in received[0]


async def test_first_turn_prefix_rejects_integer_prompt_without_stringifying(trial_context):
    sentinel = 424242424
    plugin = OpenAICompletionsExecutor(validate({
        'base_url': 'http://127.0.0.1:9', 'model': 'target', 'cache_isolation': 'first_turn_prefix',
    }))
    ctx = trial_context('executor')
    payload = json.dumps({'prompt': [sentinel, 7]}, separators=(',', ':')).encode()
    turn = Turn(id='t', request_payload_ref=ctx.payloads.append(payload),
                input_kind='completion', requested_output_tokens=2)
    session = Session(turns=[turn], id='session-token-ids')
    session.link()
    ctx.payloads.seal()
    try:
        settings = plugin.settings_for_trial(ExecutorTrial('trial'))
        spec = plugin.build_request(AttemptInput.capture(session, turn, {}, attempt=1, payloads=ctx.payloads), settings)
        with pytest.raises(ValueError, match='integer-array') as failure:
            await spec.build_body(spec)
        assert str(sentinel) not in str(failure.value)
        assert str(sentinel) not in repr(failure.value)
    finally:
        ctx.payloads.close()


@pytest.fixture
def cache_prefix_input():
    stores = []

    def capture(payload, *, with_headers=False, input_kind="completion", context_mode="snapshot"):
        store = BlobStore()
        stores.append(store)
        turn = Turn(store.append(payload), id="turn", input_kind=input_kind, context_mode=context_mode,
                    requested_output_tokens=8,
                    extra_headers_payload_ref=store.append(b'{"X-Test":"record"}') if with_headers else None)
        session = Session(id="session", turns=[turn])
        session.link()
        store.seal()
        return AttemptInput.capture(session, turn, {}, attempt=1, payloads=store)

    yield capture
    for store in stores:
        store.close()


def _cache_prefix_plugin():
    return OpenAICompletionsExecutor(validate({
        "base_url": "http://127.0.0.1:1", "model": "target", "cache_isolation": "salt",
    }))


def test_cache_prefix_returns_original_token_ids_in_order(cache_prefix_input):
    payload = b'{"prompt":[10,11,0,11,21]}'
    value = cache_prefix_input(payload)
    plugin = _cache_prefix_plugin()
    trial = ExecutorTrial("trial", {"min_tokens": 1})

    assert json.loads(plugin.build_cache_prefix(value, trial, 4)) == {"prompt": [10, 11, 0, 11]}
    assert value.turn.requested_output_tokens == 8
    assert "request_parameters" not in plugin.settings
    assert trial.request_parameters["min_tokens"] == 1
    with value.payloads.view(value.turn.request_payload_ref) as original:
        assert bytes(original) == payload


@pytest.mark.parametrize("token_count", [0, -1, 3, 4, True, 2.0])
def test_cache_prefix_rejects_counts_outside_strict_prefix(cache_prefix_input, token_count):
    value = cache_prefix_input(b'{"prompt":[10,11,12]}')
    with pytest.raises(ValueError, match="token_count"):
        _cache_prefix_plugin().build_cache_prefix(value, ExecutorTrial("trial"), token_count)


@pytest.mark.parametrize("payload", [
    b"null", b"{", b'{"input":[10,11]}', b'{"prompt":"sensitive"}', b'{"prompt":[]}',
    b'{"prompt":[10,11],"suffix":"sensitive"}', b'{"prompt":[[10,11],[12,13]]}',
    b'{"prompt":[10,11,-1]}', b'{"prompt":[10,true,12]}', b'{"prompt":[10,1.0,12]}',
    b'{"prompt":[10,11,"sensitive"]}',
])
def test_cache_prefix_rejects_payloads_other_than_one_integer_array(cache_prefix_input, payload):
    value = cache_prefix_input(payload)
    with pytest.raises(ValueError, match="integer.*prompt") as failure:
        _cache_prefix_plugin().build_cache_prefix(value, ExecutorTrial("trial"), 1)
    assert "sensitive" not in str(failure.value)


def test_cache_prefix_rejects_per_record_headers(cache_prefix_input):
    value = cache_prefix_input(b'{"prompt":[10,11,12]}', with_headers=True)
    with pytest.raises(ValueError, match="per-record headers"):
        _cache_prefix_plugin().build_cache_prefix(value, ExecutorTrial("trial"), 1)


@pytest.mark.parametrize("input_kind,context_mode", [("chat", "snapshot"), ("completion", "recorded")])
def test_cache_prefix_requires_completion_snapshot(cache_prefix_input, input_kind, context_mode):
    value = cache_prefix_input(b'{"prompt":[10,11,12]}', input_kind=input_kind, context_mode=context_mode)
    with pytest.raises(ValueError, match="completion snapshot"):
        _cache_prefix_plugin().build_cache_prefix(value, ExecutorTrial("trial"), 1)


@pytest.mark.parametrize("key,value", [
    ("truncate_prompt_tokens", 8), ("prompt_embeds", "sensitive"), ("suffix", "sensitive"),
    ("min_tokens", 2), ("min_tokens", "2"), ("min_tokens", True),
])
def test_cache_prefix_rejects_conflicting_effective_parameters(cache_prefix_input, key, value):
    parameters = {key: value}
    plugin = _cache_prefix_plugin()
    trial = ExecutorTrial("trial", parameters)
    attempt = cache_prefix_input(b'{"prompt":[10,11,12]}')
    with pytest.raises(ValueError, match=key) as failure:
        plugin.build_cache_prefix(attempt, trial, 1)
    assert "sensitive" not in str(failure.value)


def test_cache_prefix_uses_normal_completions_parameter_validation(cache_prefix_input):
    value = cache_prefix_input(b'{"prompt":[10,11,12]}')
    trial = ExecutorTrial("trial", {"n": 2})
    with pytest.raises(ValueError, match="n=best_of=1"):
        _cache_prefix_plugin().build_cache_prefix(value, trial, 1)


def test_cache_prefix_unsupported_by_default(cache_prefix_input):
    plugin = openai_chat.OpenAIChatExecutor(openai_chat.validate({
        "base_url": "http://127.0.0.1:1", "model": "target",
    }))
    value = cache_prefix_input(b'{"messages":[{"role":"user","content":"q"}]}', input_kind="chat")
    with pytest.raises(ValueError, match="token_prefix"):
        plugin.build_cache_prefix(value, ExecutorTrial("trial"), 1)


@pytest.mark.parametrize('include_done', [True, False])
async def test_empty_stream_persists_status_usage_and_output_availability(tmp_path, private_sealing_root, include_done):
    source = tmp_path / 'source.jsonl'
    source.write_text(json.dumps({'id': 'empty', 'prompt': [11, 12], 'requested_output_tokens': 532}) + '\n')

    async def complete(request):
        body = await request.json()
        assert body['prompt'] == [11, 12]
        assert body['max_tokens'] == 532 and body['ignore_eos'] is True
        assert body['stream_options'] == {'include_usage': True}
        chunks = [
            {'choices': [{'index': 0, 'text': '', 'finish_reason': None}]},
            {'choices': [{'index': 0, 'text': '', 'finish_reason': 'length'}]},
            {'choices': [], 'usage': {'prompt_tokens': 2, 'completion_tokens': 532, 'total_tokens': 534}},
        ]
        data = ''.join('data: ' + json.dumps(chunk) + '\n\n' for chunk in chunks)
        data = (data + ('data: [DONE]\n\n' if include_done else '')).encode()
        response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await response.prepare(request)
        for offset in range(0, len(data), 7):
            await response.write(data[offset:offset + 7])
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post('/v1/completions', complete)
    async with TestServer(app) as server:
        config = {'pipeline': {
            'loader': {'plugin': 'hf-datasets', 'settings': {
                'dataset': 'json', 'split': 'train', 'data_files': str(source),
                'cache_dir': str(tmp_path / 'loader-cache'),
            }},
            'normalization': {'plugin': 'tokenize-prompt', 'settings': {}},
            'selector': {'plugin': 'all', 'settings': {}},
            'executor': {'plugin': 'openai-completions', 'settings': {
                'base_url': str(server.make_url('')).rstrip('/'), 'model': 'target', 'stream': True,
            }},
            'scheduler': {'plugin': 'turn-closed-loop', 'settings': {'max_concurrency': 1}},
            'metrics': {'plugin': 'standard', 'settings': {}},
            'saver': {'plugin': 'sqlite', 'settings': {'path': str(tmp_path / 'empty.sqlite')}},
            'exporter': {},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)

    expected_status = 'succeeded' if include_done else 'failed'
    assert run.status == expected_status

    def read_results():
        reader = SQLiteResultReader(Path(run.artifacts['database']))
        turns = tuple(reader.iter_turn_records(run.id))
        aggregate_names = ('success_rate', 'succeeded', 'failed', 'total_prompt_tokens',
                           'total_completion_tokens', 'mean_output_tokens', 'output_tokens')
        population = reader.metric_points(run.id, scope='trial', scope_id=turns[0]['trial_id'],
                                          window='overall', names=aggregate_names)
        return (reader.run_record(run.id), turns, tuple(reader.iter_attempt_records(run.id)),
                population, reader.read_updates().measurement_contract)

    stored_run, turns, attempts, population, contract = await asyncio.to_thread(read_results)
    assert contract == 'standard-window-v15'
    assert stored_run.status == expected_status
    assert stored_run.counts['turns'] == 1
    assert stored_run.counts['succeeded_turns'] == (1 if include_done else 0)
    assert stored_run.counts['failed_turns'] == (0 if include_done else 1)
    assert len(turns) == len(attempts) == 1
    assert turns[0]['status'] == attempts[0]['status'] == expected_status
    assert turns[0]['error'] == attempts[0]['error'] == (None if include_done else 'IncompleteResponse')
    assert turns[0]['usage']['completion_tokens'] == attempts[0]['usage']['completion_tokens'] == 532
    request = turns[0]['measurements']['request']
    assert request['http_status'] == 200 and request['finish_reason'] == 'length'
    assert request['response_completed_ns'] >= request['started_ns']
    assert request['output_event_count'] == request['output_chars'] == 0
    assert request['first_output_ns'] is request['last_output_ns'] is None
    metrics = turns[0]['metrics']
    assert metrics['e2e']['availability'] == 'available'
    assert metrics['ttft']['availability'] == 'unavailable'
    assert metrics['ttft']['unavailable_reason'] == 'no_output_events'
    assert all(value is None for value in metrics['ttft']['statistics'].values())
    for name in ('tpot', 'itl'):
        assert metrics[name]['availability'] == 'unavailable'
        assert metrics[name]['unavailable_reason'] == 'insufficient_output_events'
        assert all(value is None for value in metrics[name]['statistics'].values())
    assert all(metric['formula_version'] == 'standard-window-v15' for metric in population.values())
    assert population['success_rate']['statistics']['value'] == (1.0 if include_done else 0.0)
    assert population['succeeded']['statistics']['value'] == (1 if include_done else 0)
    assert population['failed']['statistics']['value'] == (0 if include_done else 1)
    assert population['total_prompt_tokens']['statistics']['value'] == (2 if include_done else 0)
    assert population['total_completion_tokens']['statistics']['value'] == (532 if include_done else 0)
    if include_done:
        assert population['mean_output_tokens']['statistics']['value'] == 532
        assert population['output_tokens']['statistics']['am'] == 532
    else:
        assert population['mean_output_tokens']['availability'] == 'unavailable'
        assert population['mean_output_tokens']['unavailable_reason'] == 'no_samples'
        assert population['mean_output_tokens']['statistics']['value'] is None
        tokens = population['output_tokens']
        assert tokens['statistics']['n'] == tokens['statistics']['eligible_n'] == 0
        assert tokens['statistics']['am'] is None
        assert tokens['statistic_metadata']['am']['availability'] == 'unavailable'
        assert tokens['statistic_metadata']['am']['unavailable_reason'] == 'no_samples'
