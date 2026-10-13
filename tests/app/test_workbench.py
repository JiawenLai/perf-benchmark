from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app
from perf_benchmark.app.results import web as workbench


@pytest.fixture
def assets(tmp_path, monkeypatch):
    directory = tmp_path / 'static'
    (directory / 'assets').mkdir(parents=True)
    (directory / 'index.html').write_text('<html lang="zh-CN"><div id="root"></div></html>')
    (directory / 'assets' / 'index-12345678.js').write_text('export const ready=true;')
    monkeypatch.setattr(workbench, 'ASSETS', directory)
    return directory


async def test_readonly_workbench_assets_and_api_cache(tmp_path, assets):
    async with TestClient(TestServer(create_app(tmp_path, grafana_url='https://example.test/grafana/'))) as client:
        response = await client.get('/')
        assert response.status == 200 and response.headers['Cache-Control'] == 'no-store'
        response = await client.get('/assets/index-12345678.js')
        assert response.status == 200
        assert response.headers['Cache-Control'] == 'public, max-age=31536000, immutable'
        meta = await client.get('/api/workbench')
        assert await meta.json() == {'control_enabled': False, 'grafana_url': 'https://example.test/grafana'}
        assert meta.headers['Cache-Control'] == 'no-store'
        assert (await client.get('/api/control/jobs')).status == 404
        for path in ('/assets/missing-12345678.js', '/api/unknown', '/runs/anything', '/assets/index.html'):
            missing = await client.get(path)
            assert missing.status == 404 and missing.headers['Cache-Control'] == 'no-store'


async def test_missing_build_keeps_formal_api_available(tmp_path, monkeypatch):
    monkeypatch.setattr(workbench, 'ASSETS', tmp_path / 'not-built')
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        response = await client.get('/')
        assert response.status == 503 and 'not built' in await response.text()
        assert (await client.get('/health')).status == 200
        assert (await client.get('/api/runs')).status == 200


async def test_static_resources_never_follow_symlink(tmp_path, assets):
    outside = tmp_path / 'secret.js'
    outside.write_text('PRIVATE')
    (assets / 'assets' / 'secret-12345678.js').symlink_to(outside)
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        response = await client.get('/assets/secret-12345678.js')
        assert response.status == 404 and 'PRIVATE' not in await response.text()


async def test_static_resources_never_follow_directory_symlink(tmp_path, assets):
    outside = tmp_path / 'private'
    outside.mkdir()
    (outside / 'secret-12345678.js').write_text('PRIVATE')
    (assets / 'assets' / 'index-12345678.js').unlink()
    (assets / 'assets').rmdir()
    (assets / 'assets').symlink_to(outside, target_is_directory=True)
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        response = await client.get('/assets/secret-12345678.js')
        assert response.status == 404 and 'PRIVATE' not in await response.text()


async def test_unreadable_job_identity_preserves_handles_and_cancellation(tmp_path, monkeypatch):
    import sqlite3
    from types import SimpleNamespace
    from perf_benchmark.app.control import CONTROL
    from perf_benchmark.app.results.service import SERVICE

    class Process:
        returncode = None
        def send_signal(self, sig): self.returncode = 0
        async def wait(self): return self.returncode

    app = create_app(tmp_path, config_root=tmp_path)
    control = app[CONTROL]
    for name in ('broken', 'valid'):
        control.jobs[name] = {'process': Process(), 'config': name + '.yaml', 'sqlite': name}
    def reader(path):
        if path == 'broken':
            raise sqlite3.DatabaseError('not a database')
        return SimpleNamespace(run_ids=lambda: ['formal-run-id'])
    monkeypatch.setattr(app[SERVICE].catalog.plugin, 'open_reader', reader)
    async with TestClient(TestServer(app)) as client:
        response = await client.get('/api/control/jobs')
        assert response.status == 200
        jobs = (await response.json())['jobs']
        assert [job['id'] for job in jobs] == ['broken', 'valid']
        assert [job['run_id'] for job in jobs] == [None, 'formal-run-id']
        assert (await client.post('/api/control/cancel', json={'id': 'broken'})).status == 200
        assert control.jobs['broken']['process'].returncode == 0


@pytest.mark.parametrize('value', ['ftp://example.test', 'https://user:secret@example.test',
                                 'https://example.test/?token=x', '//example.test',
                                 'https://example.test/#fragment', 'https://example.test/\n'])
def test_public_navigation_url_rejects_credentials_and_ambiguous_addresses(tmp_path, value):
    with pytest.raises(ValueError, match='grafana-url'):
        create_app(tmp_path, grafana_url=value)


def test_release_static_assets_are_declared():
    import tomllib
    settings = tomllib.loads((Path(__file__).parents[2] / 'pyproject.toml').read_text())
    assert 'perf_benchmark/app/workbench/**/*' in settings['tool']['maturin']['include']
