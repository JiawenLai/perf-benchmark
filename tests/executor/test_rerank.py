import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


@pytest.mark.parametrize('shape,expected_status,expected_usage', [
    ('sglang', 'succeeded', {}),
    ('cohere', 'succeeded', {'prompt_tokens': 7, 'total_tokens': 7}),
    ('duplicate-list-index', 'failed', {}),
    ('object-dual-score', 'failed', {}),
])
async def test_rerank_response_shape_reaches_sqlite(
    tmp_path, private_sealing_root, tokenizer_path, shape, expected_status, expected_usage,
):
    documents = ['a', 'b', 'c', 'd', 'e']
    source = tmp_path / 'source.jsonl'
    source.write_text(json.dumps({'id': 'ranking', 'query': 'q', 'documents': documents}) + '\n')
    rankings = {
        'sglang': [
            {'index': 4, 'score': 0.9, 'meta_info': None},
            {'index': 1, 'score': 0.8}, {'index': 3, 'score': 0.7},
            {'index': 0, 'score': 0.6}, {'index': 2, 'score': 0.1},
        ],
        'cohere': {'results': [
            {'index': 4, 'relevance_score': 0.9}, {'index': 1, 'relevance_score': 0.8},
            {'index': 3, 'relevance_score': 0.7}, {'index': 0, 'relevance_score': 0.6},
            {'index': 2, 'relevance_score': 0.1},
        ], 'usage': {'prompt_tokens': 7, 'total_tokens': 7}},
        'duplicate-list-index': [
            {'index': 4, 'score': 0.9}, {'index': 4, 'score': 0.8},
            {'index': 3, 'score': 0.7}, {'index': 0, 'score': 0.6},
            {'index': 2, 'score': 0.1},
        ],
        'object-dual-score': {'results': [
            {'index': 4, 'relevance_score': 0.9, 'score': 0.9},
            {'index': 1, 'relevance_score': 0.8}, {'index': 3, 'relevance_score': 0.7},
            {'index': 0, 'relevance_score': 0.6}, {'index': 2, 'relevance_score': 0.1},
        ]},
    }

    async def rank(request):
        body = await request.json()
        assert body['query'] == 'q' and body['documents'] == documents
        assert body['model'] == 'target' and body['return_documents'] is False
        assert 'top_n' not in body
        return web.json_response(rankings[shape])

    app = web.Application()
    app.router.add_post('/v1/rerank', rank)
    async with TestServer(app) as server:
        config = {'pipeline': {
            'loader': {'plugin': 'hf-datasets', 'settings': {
                'dataset': 'json', 'split': 'train', 'data_files': str(source),
                'cache_dir': str(tmp_path / 'loader-cache'),
            }},
            'normalization': {'plugin': 'rerank', 'settings': {'tokenizer_path': str(tokenizer_path)}},
            'selector': {'plugin': 'all', 'settings': {}},
            'executor': {'plugin': 'rerank', 'settings': {
                'base_url': str(server.make_url('')).rstrip('/'), 'model': 'target',
            }},
            'scheduler': {'plugin': 'turn-closed-loop', 'settings': {'max_concurrency': 1}},
            'metrics': {'plugin': 'standard', 'settings': {}},
            'saver': {'plugin': 'sqlite', 'settings': {'path': str(tmp_path / 'ranking.sqlite')}},
            'exporter': {},
        }}
        run = await Coordinator().execute(config, base_dir=tmp_path)

    def read_results():
        reader = SQLiteResultReader(Path(run.artifacts['database']))
        turns = tuple(reader.iter_turn_records(run.id))
        population = reader.metric_points(
            run.id, scope='trial', scope_id=turns[0]['trial_id'], window='overall',
            names=('success_rate', 'mean_input_tokens', 'mean_output_tokens', 'total_completion_tokens'),
        )
        return reader.run_record(run.id), turns, tuple(reader.iter_attempt_records(run.id)), population

    stored_run, turns, attempts, population = await asyncio.to_thread(read_results)
    assert run.status == stored_run.status == expected_status
    assert len(turns) == len(attempts) == 1
    assert turns[0]['status'] == attempts[0]['status'] == expected_status
    assert turns[0]['error'] == attempts[0]['error'] == (
        None if expected_status == 'succeeded' else 'ProtocolError'
    )
    assert turns[0]['usage'] == attempts[0]['usage'] == expected_usage
    request = turns[0]['measurements']['request']
    assert request['http_status'] == 200 and request['response_mode'] == 'non_stream'
    assert request['output_kind'] == 'non_text'
    assert request['output_chars'] == request['output_event_count'] == 0
    assert request['first_output_ns'] is request['last_output_ns'] is None
    assert request['response_completed_ns'] >= request['started_ns']
    assert population['success_rate']['statistics']['value'] == (
        1.0 if expected_status == 'succeeded' else 0.0
    )
    if expected_status == 'succeeded':
        metrics = turns[0]['metrics']
        assert metrics['e2e']['availability'] == 'available'
        for name in ('ttft', 'tpot', 'itl', 'prefill_throughput', 'decode_throughput'):
            assert metrics[name]['availability'] == 'unavailable'
            assert metrics[name]['unavailable_reason'] == 'non_streaming_response'
            assert all(value is None for value in metrics[name]['statistics'].values())
        output = metrics['output_tokens']
        assert output['availability'] == 'unavailable'
        assert output['unavailable_reason'] == 'usage_not_reported'
        assert all(value is None for value in output['statistics'].values())
        assert population['mean_output_tokens']['availability'] == 'unavailable'
        assert population['mean_output_tokens']['unavailable_reason'] == 'usage_not_reported'
        assert population['total_completion_tokens']['statistics']['value'] is None
        if shape == 'sglang':
            assert metrics['input_tokens']['availability'] == 'unavailable'
            assert metrics['input_tokens']['unavailable_reason'] == 'usage_not_reported'
            assert all(value is None for value in metrics['input_tokens']['statistics'].values())
            assert population['mean_input_tokens']['statistics']['value'] is None
        else:
            assert metrics['input_tokens']['statistics']['value'] == 7
            assert population['mean_input_tokens']['statistics']['value'] == 7
