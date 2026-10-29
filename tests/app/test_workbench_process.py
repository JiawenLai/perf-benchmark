"""Real CLI child control against a local HTTP fixture, not model capacity evidence."""
import asyncio
import json

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import yaml

from perf_benchmark.app.results import create_app


async def test_control_publishes_actual_run_identity_and_cancels_cli_child(tmp_path, tokenizer_path, monkeypatch):
    monkeypatch.setattr('perf_benchmark.app.results.service.monotonic', lambda: 100.0)
    received, release = asyncio.Event(), asyncio.Event()
    async def completion(request):
        received.set()
        await release.wait()
        return web.json_response({'choices': [{'message': {'content': 'ok'}}],
                                 'usage': {'prompt_tokens': 10, 'completion_tokens': 1}})
    model = web.Application()
    model.router.add_post('/v1/chat/completions', completion)
    source = tmp_path / 'input.jsonl'
    source.write_text(json.dumps({'id': 'one', 'question': 'hello', 'chatgpt_answers': ['ok'], 'human_answers': []})+'\n')
    config_root = tmp_path / 'configs'
    result_root = tmp_path / 'results'
    config_root.mkdir()
    result_root.mkdir()
    async with TestServer(model) as server:
        config = {'name': 'control-http-fixture', 'logging': {'level': 'WARNING'},
                  'observation': {'enabled': False}, 'pipeline': {
            'loader': {'plugin': 'hf-datasets', 'settings': {'dataset': 'json', 'data_files': [str(source)], 'split': 'train'}},
            'normalization': {'plugin': 'openqa', 'settings': {'tokenizer_path': str(tokenizer_path)}},
            'selector': {'plugin': 'all', 'settings': {}},
            'executor': {'plugin': 'openai-chat', 'settings': {'base_url': str(server.make_url('')).rstrip('/'), 'model': 'fixture', 'stream': False, 'max_tokens': 8}},
            'scheduler': {'plugin': 'turn-closed-loop', 'settings': {'max_concurrency': 1, 'stop': {'session_count': 1}, 'on_exhausted': 'error'}},
            'metrics': {'plugin': 'standard', 'settings': {}},
            'saver': {'plugin': 'sqlite', 'settings': {'path': str(result_root / 'unused.sqlite')}},
            'exporter': {}}}
        (config_root / 'run.yaml').write_text(yaml.safe_dump(config))
        async with TestClient(TestServer(create_app(result_root, config_root=config_root))) as client:
            # A cached empty catalog must not make the newly published link 404.
            assert (await (await client.get('/api/runs')).json())['total'] == 0
            started = await client.post('/api/control/start', json={'config': 'run.yaml'})
            assert started.status == 200
            handle = (await started.json())['id']
            try:
                await asyncio.wait_for(received.wait(), 30)
                jobs = (await (await client.get('/api/control/jobs')).json())['jobs']
                run_id = jobs[0]['run_id']
                assert run_id and run_id != handle
                assert (await client.get('/api/runs/'+run_id)).status == 200
                cancelled = await client.post('/api/control/cancel', json={'id': handle})
                assert await cancelled.json() == {'cancel_requested': True}
                for _ in range(100):
                    jobs = (await (await client.get('/api/control/jobs')).json())['jobs']
                    if jobs[0]['process_state'] == 'exited':
                        break
                    await asyncio.sleep(.1)
                assert jobs[0]['process_state'] == 'exited'
                run = (await (await client.get('/api/runs/'+run_id)).json())['items'][0]
                assert run['status'] == 'cancelled'
            finally:
                release.set()
