from pathlib import Path
import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app


@pytest.fixture
def scenario():
    return Path('examples/quickstart-openai.yaml').read_text()


async def test_upload_validates_catalog_preview_and_launches_same_file(tmp_path, scenario, monkeypatch):
    monkeypatch.setenv('PERF_TARGET_API_KEY', 'test-only-key')
    calls = []
    async def spawn(*args, **kwargs):
        calls.append(args)
        async def wait(): return 0
        output = asyncio.StreamReader()
        output.feed_eof()
        return SimpleNamespace(returncode=0, wait=wait, stdout=output)
    monkeypatch.setattr('asyncio.create_subprocess_exec', spawn)
    async with TestClient(TestServer(create_app(tmp_path, config_root=tmp_path))) as client:
        response = await client.post('/api/control/upload', json={'name': 'my-scenario.yaml', 'content': scenario})
        assert response.status == 200, await response.text()
        assert await response.json() == {'config': 'my-scenario.yaml'}
        stored = tmp_path / 'my-scenario.yaml'
        assert stored.read_text() == scenario
        assert stored.stat().st_mode & 0o777 == 0o600
        catalog = await (await client.get('/api/control/configs')).json()
        assert [name for name in catalog['configs'] if name not in catalog['titles']] == ['my-scenario.yaml']
        assert (await client.get('/api/control/config?name=my-scenario.yaml')).status == 200
        assert (await client.post('/api/control/start', json={'config': 'my-scenario.yaml'})).status == 200
        assert str(stored) in calls[0]
        assert scenario not in str(calls)
        assert (await client.post('/api/control/upload', json={'name': 'my-scenario.yaml', 'content': scenario})).status == 409
        assert stored.read_text() == scenario


@pytest.mark.parametrize('name, content', [('../escape.yaml', 'pipeline: {}'), ('secret.txt', 'pipeline: {}'), ('broken.yaml', 'token: [PRIVATE'), ('invalid.yaml', 'pipeline: {}'), ('large.yaml', 'x' * 262145), ('empty.yaml', '')], ids=['traversal', 'extension', 'syntax', 'plugin', 'size', 'empty'])
async def test_upload_rejects_invalid_without_files_or_source_echo(tmp_path, name, content):
    async with TestClient(TestServer(create_app(tmp_path, config_root=tmp_path))) as client:
        response = await client.post('/api/control/upload', json={'name': name, 'content': content})
        assert response.status == 400
        assert 'PRIVATE' not in await response.text()
        assert not list(tmp_path.glob('*'))


async def test_upload_keeps_same_origin_and_readonly_boundary(tmp_path, scenario):
    async with TestClient(TestServer(create_app(tmp_path, config_root=tmp_path))) as client:
        response = await client.post('/api/control/upload', json={'name': 'x.yaml', 'content': scenario}, headers={'Origin': 'https://elsewhere.invalid'})
        assert response.status == 403
        assert not list(tmp_path.glob('*'))
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        assert (await client.post('/api/control/upload', json={})).status == 404
