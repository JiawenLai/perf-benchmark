import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from transformers import PreTrainedTokenizerFast

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


async def test_raw_bailian_to_timeline_completions_and_sqlite(tmp_path):
    vocabulary = {'[UNK]': 0, **{f'token-{i}': i for i in range(1, 33)}}
    tokenizer = PreTrainedTokenizerFast(tokenizer_object=Tokenizer(WordLevel(vocabulary, unk_token='[UNK]')),
                                       unk_token='[UNK]')
    tokenizer.save_pretrained(tmp_path / 'tokenizer')
    source = tmp_path / 'bailian.jsonl'
    source.write_text('\n'.join(json.dumps(row) for row in [
        {'chat_id': 1, 'parent_chat_id': -1, 'turn': 1, 'timestamp': 100.01,
         'input_length': 20, 'output_length': 3, 'hash_ids': [10, 20], 'type': 'To-C'},
        {'chat_id': 1, 'parent_chat_id': -1, 'turn': 0, 'timestamp': 100.0,
         'input_length': 16, 'output_length': 2, 'hash_ids': [10], 'type': 'To-C'},
    ]))
    received = []
    async def complete(request):
        body = await request.json()
        received.append(body)
        response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await response.prepare(request)
        record = {'choices': [{'index': 0, 'text': 'ok', 'finish_reason': 'length'}],
                  'usage': {'prompt_tokens': len(body['prompt']), 'completion_tokens': body['max_tokens']}}
        await response.write(('data: ' + json.dumps(record) + '\n\ndata: [DONE]\n\n').encode())
        await response.write_eof()
        return response
    app = web.Application()
    app.router.add_post('/v1/completions', complete)
    async with TestServer(app) as server:
        config = {'name': 'raw-trace', 'seed': 7, 'pipeline': {
            'loader': {'plugin': 'hf-datasets', 'settings': {'dataset': 'json', 'split': 'train',
                       'data_files': [str(source)], 'batch_rows': 1}},
            'normalization': {'plugin': 'production-trace', 'settings': {'source': 'qwen-bailian',
                             'tokenizer_path': 'tokenizer', 'max_context_tokens': 64}},
            'selector': {'plugin': 'trace-timeline', 'settings': {}},
            'executor': {'plugin': 'openai-completions', 'settings': {
                        'base_url': str(server.make_url('')).rstrip('/'), 'model': 'mock'}},
            'scheduler': {'plugin': 'trace-timeline', 'settings': {'max_concurrency': 2, 'max_pending_requests': 8}},
            'metrics': {'plugin': 'standard', 'settings': {}},
            'saver': {'plugin': 'sqlite', 'settings': {'path': str(tmp_path / 'run.db')}},
            'exporter': {},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)
    assert run.status == 'succeeded'
    assert [len(body['prompt']) for body in received] == [16, 20]
    assert received[0]['prompt'] == received[1]['prompt'][:16]
    assert all(token in range(1, 33) for body in received for token in body['prompt'])
    assert [body['max_tokens'] for body in received] == [2, 3]
    reader = SQLiteResultReader(Path(run.artifacts['database']))
    assert reader.summary(run.id)['session_count'] == 2
    turns = reader.turn_records(run.id)
    assert all(t['metadata']['trace_mode'] == 'timeline' for t in turns)
    assert all(t['metadata']['source_session_id'] == '1' for t in turns)
    assert all('prompt' not in t for t in turns)


async def test_agentx_causal_start_edge_overlaps_parent_and_join_waits(tmp_path):
    import asyncio
    from time import perf_counter
    vocabulary = {'[UNK]': 0, **{f'token-{i}': i for i in range(1, 33)}}
    tokenizer = PreTrainedTokenizerFast(tokenizer_object=Tokenizer(WordLevel(vocabulary, unk_token='[UNK]')),
                                       unk_token='[UNK]')
    tokenizer.save_pretrained(tmp_path / 'tokenizer')
    source = tmp_path / 'agentx.jsonl'
    source.write_text(json.dumps({'id': 'root', 'hash_id_scope': 'local', 'block_size': 8, 'requests': [
        {'type': 's', 't': 0, 'in': 8, 'out': 2, 'model': 'mock', 'hash_ids': [1], 'api_time': 0.08},
        {'type': 'subagent', 't': 0.01, 'agent_id': 'child', 'status': 'completed', 'requests': [
            {'type': 's', 't': 0.01, 'in': 16, 'out': 2, 'model': 'mock', 'hash_ids': [1, 2]}]},
        {'type': 's', 't': 0.09, 'in': 24, 'out': 2, 'model': 'mock', 'hash_ids': [1, 2, 3]},
    ]}))
    starts, finishes = {}, {}
    async def complete(request):
        body = await request.json()
        length = len(body['prompt'])
        starts[length] = perf_counter()
        if length == 8:
            await asyncio.sleep(0.08)
        response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await response.prepare(request)
        record = {'choices': [{'index': 0, 'text': 'ok', 'finish_reason': 'length'}],
                  'usage': {'prompt_tokens': length, 'completion_tokens': 2}}
        await response.write(('data: ' + json.dumps(record) + '\n\ndata: [DONE]\n\n').encode())
        await response.write_eof()
        finishes[length] = perf_counter()
        return response
    app = web.Application()
    app.router.add_post('/v1/completions', complete)
    async with TestServer(app) as server:
        config = causal_config(tmp_path, source, server)
        run = await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 30)
    assert run.status == 'succeeded'
    assert starts[8] < starts[16] < finishes[8]
    assert starts[24] >= max(finishes[8], finishes[16])
    reader = SQLiteResultReader(Path(run.artifacts['database']))
    assert reader.summary(run.id)['session_count'] == 2
    trial = reader.trials(run.id)[0]
    assert trial['scheduling'] is not None
    coverage = trial['scheduling']['graph_coverage']
    assert coverage == [{'graph_id': 'root', 'selected': 3, 'started': 3, 'completed': 3, 'blocked': 0, 'reason': None}]
    turns = reader.turn_records(run.id)
    assert len(turns) == 3
    assert all(t['metadata']['dependency_source'] == 'reconstructed_weka' for t in turns)
    assert all(t['measurements']['eligibility_finished_ns'] <= t['measurements']['request']['started_ns'] for t in turns)


def causal_config(tmp_path, source, server):
    config = {'name': 'causal', 'seed': 7, 'pipeline': {
        'loader': {'plugin': 'hf-datasets', 'settings': {'dataset': 'json', 'split': 'train',
                   'data_files': [str(source)], 'batch_rows': 1}},
        'normalization': {'plugin': 'production-trace', 'settings': {'source': 'agentx', 'mode': 'causal',
                         'root_interval_s': 1, 'tokenizer_path': 'tokenizer', 'max_context_tokens': 64}},
        'selector': {'plugin': 'trace-causal', 'settings': {}},
        'executor': {'plugin': 'openai-completions', 'settings': {
                    'base_url': str(server.make_url('')).rstrip('/'), 'model': 'mock'}},
        'scheduler': {'plugin': 'trace-causal', 'settings': {'max_concurrency': 2, 'max_active_sessions': 2}},
        'metrics': {'plugin': 'standard', 'settings': {}},
        'saver': {'plugin': 'sqlite', 'settings': {'path': str(tmp_path / 'causal.db')}},
        'exporter': {},
    }}
    return config


async def test_causal_cancel_while_waiting_does_not_create_request(tmp_path, tokenizer_path):
    import asyncio
    from perf_benchmark.runtime.cancellation import CancellationToken
    source = tmp_path/'agentx.jsonl'
    source.write_text(json.dumps({'id': 'root', 'hash_id_scope': 'local', 'block_size': 8, 'requests': [
        {'type': 's', 't': 0, 'in': 8, 'out': 2, 'hash_ids': [1]},
        {'type': 'subagent', 't': 60, 'agent_id': 'child', 'status': 'async_launched', 'requests': [
            {'type': 's', 't': 60, 'in': 16, 'out': 2, 'hash_ids': [1,2]}]},
    ]}))
    token = CancellationToken()
    sent = []
    async def complete(request):
        sent.append(await request.json())
        asyncio.get_running_loop().call_later(.03, token.cancel, 'test_cancel')
        return web.Response(text='data: {"choices":[{"index":0,"text":"ok","finish_reason":"length"}],"usage":{"completion_tokens":2}}\n\ndata: [DONE]\n\n', content_type='text/event-stream')
    app = web.Application()
    app.router.add_post('/v1/completions', complete)
    async with TestServer(app) as server:
        config = causal_config(tmp_path, source, server)
        config['pipeline']['normalization']['settings']['tokenizer_path'] = str(ordinary_tokenizer(tmp_path))
        run = await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path, cancellation=token), 20)
    reader = SQLiteResultReader(Path(run.artifacts['database']))
    assert run.status == 'cancelled' and len(sent) == 1
    assert len(reader.turn_records(run.id)) == 1
    scheduling = reader.trials(run.id)[0]['scheduling']
    assert scheduling is not None
    coverage = scheduling['graph_coverage'][0]
    assert coverage['selected'] == 2 and coverage['blocked'] == 1
    assert reader.summary(run.id)['session_count'] == 1


async def test_causal_request_failure_releases_completion_dependency(tmp_path, tokenizer_path):
    import asyncio
    source = tmp_path/'agentx.jsonl'
    source.write_text(json.dumps({'id': 'root', 'hash_id_scope': 'local', 'block_size': 8, 'requests': [
        {'type': 's', 't': 0, 'in': 8, 'out': 2, 'hash_ids': [1], 'api_time': .001},
        {'type': 's', 't': .002, 'in': 16, 'out': 2, 'hash_ids': [1,2]},
    ]}))
    sent = []
    async def complete(request):
        sent.append(await request.json())
        if len(sent) == 1:
            return web.json_response({'error': {'message': 'upstream failed'}}, status=500)
        return web.Response(text='data: {"choices":[{"index":0,"text":"ok","finish_reason":"length"}],"usage":{"completion_tokens":2}}\n\ndata: [DONE]\n\n', content_type='text/event-stream')
    app = web.Application()
    app.router.add_post('/v1/completions', complete)
    async with TestServer(app) as server:
        config = causal_config(tmp_path, source, server)
        config['pipeline']['normalization']['settings']['tokenizer_path'] = str(ordinary_tokenizer(tmp_path))
        run = await asyncio.wait_for(Coordinator().execute(config, base_dir=tmp_path), 20)
    reader = SQLiteResultReader(Path(run.artifacts['database']))
    assert len(sent) == 2
    assert [row['status'] for row in reader.turn_records(run.id)] == ['failed', 'succeeded']
    scheduling = reader.trials(run.id)[0]['scheduling']
    assert scheduling is not None
    assert scheduling['graph_coverage'][0]['blocked'] == 0


def ordinary_tokenizer(tmp_path):
    vocabulary = {'[UNK]': 0, **{f'token-{i}': i for i in range(1, 33)}}
    tokenizer = PreTrainedTokenizerFast(tokenizer_object=Tokenizer(WordLevel(vocabulary, unk_token='[UNK]')),
                                       unk_token='[UNK]')
    path = tmp_path/'ordinary-tokenizer'
    tokenizer.save_pretrained(path)
    return path
