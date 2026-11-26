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
        assert (await client.get('/api/control/template?name=my-scenario.yaml')).status == 404


async def test_manage_custom_scenario_without_changing_builtin_or_other_files(tmp_path, scenario, monkeypatch):
    monkeypatch.setenv("PERF_TARGET_API_KEY", "test-only-key")
    configs = tmp_path / 'scenes'
    configs.mkdir()
    nested = configs / 'team'
    nested.mkdir()
    original = nested / 'mine.yaml'
    original.write_text(scenario)
    outside = tmp_path / 'outside.yaml'
    outside.write_text(scenario)
    (configs / 'link.yaml').symlink_to(outside)
    async with TestClient(TestServer(create_app(tmp_path, config_root=configs))) as client:
        catalog = await (await client.get('/api/control/configs')).json()
        preset = next(iter(catalog['titles']))
        update = '/api/control/update-scenario'
        remove = '/api/control/remove-scenario'
        for name in ('preset:unknown', '../outside.yaml', str(original), 'link.yaml', 'missing.yaml'):
            assert (await client.get('/api/control/template', params={'name': name})).status in (400, 404)
            assert (await client.post(update, json={'name': name, 'content': scenario})).status == 400
            assert (await client.post(remove, json={'name': name})).status == 400
        assert (await client.post(update, json={'name': 'team/mine.yaml', 'content': 'broken: ['})).status == 400
        assert original.read_text() == scenario
        edited = '# revised\n' + scenario
        assert (await client.post(update, json={'name': 'team/mine.yaml', 'content': edited})).status == 200
        assert original.read_text() == edited
        download = await client.get('/api/control/template', params={'name': 'team/mine.yaml'})
        assert download.status == 200
        assert download.headers['Content-Disposition'].startswith('attachment;')
        assert download.headers['Cache-Control'] == 'no-store'
        assert await download.read() == edited.encode()
        assert (await client.get('/api/control/config', params={'name': 'team/mine.yaml'})).status == 200
        assert (await client.post(remove, json={'name': 'team/mine.yaml'})).status == 200
        assert not original.exists()
        catalog = await (await client.get('/api/control/configs')).json()
        assert 'team/mine.yaml' not in catalog['configs'] and preset in catalog['configs']
        assert outside.read_text() == scenario

async def test_builtin_scenario_edits_and_removal_survive_restart(tmp_path):
    source = '/api/control/scenario-source'
    for step in range(3):
        async with TestClient(TestServer(create_app(tmp_path, config_root=tmp_path))) as client:
            catalog = await (await client.get('/api/control/configs')).json()
            if step == 2:
                assert name not in catalog['configs'] and name not in catalog['titles']
                assert (await client.post(source, json={'name': name})).status == 404
                break
            if step == 0:
                name = catalog['configs'][0]
            current = await (await client.post(source, json={'name': name})).json()
            if step == 0:
                edited = current['content'].replace(catalog['titles'][name], '本地并发测试', 1)
                payload = {'name': name, 'content': edited, 'revision': current['revision']}
                assert (await client.post('/api/control/update-scenario', json=payload)).status == 200
                assert (await client.post('/api/control/update-scenario', json=payload)).status == 409
            else:
                assert catalog['titles'][name] == '本地并发测试'
                assert current['content'] == edited
                assert (await (await client.get('/api/control/template', params={'name': name})).text()) == edited
                assert (await client.post('/api/control/remove-scenario', json={'name': name, 'revision': current['revision']})).status == 200
