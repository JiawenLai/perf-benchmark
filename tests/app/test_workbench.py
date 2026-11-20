from pathlib import Path
import asyncio
import signal
import sys

from aiohttp import web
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
        docs = await client.get('/docs')
        assert docs.status == 200 and docs.headers['Cache-Control'] == 'no-store'
        assert await docs.text() == await response.text()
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


async def test_workbench_tracks_grafana_and_tempo_readiness_without_a_restart(tmp_path):
    readiness = {"grafana": 302, "tempo": 503}

    async def check(request):
        backend = "tempo" if request.path == "/ready" else "grafana"
        return web.Response(status=readiness[backend], headers={"Location": "/login"})

    async def login(_request):
        return web.Response()

    backend = web.Application()
    backend.router.add_get("/grafana/api/health", check)
    backend.router.add_get("/ready", check)
    backend.router.add_get("/login", login)
    async with TestServer(backend) as server:
        async with TestClient(TestServer(create_app(
            tmp_path, grafana_url="https://workbench.example/grafana",
            grafana_health_url=str(server.make_url("/grafana/api/health")),
            tempo_url=str(server.make_url("/")),
        ))) as client:
            assert await (await client.get("/api/workbench")).json() == {
                "control_enabled": False, "grafana_url": None, "grafana_available": False, "tempo_available": False,
            }
            readiness["grafana"] = 200
            assert await (await client.get("/api/workbench")).json() == {
                "control_enabled": False, "grafana_url": "https://workbench.example/grafana",
                "grafana_available": True, "tempo_available": False,
            }
            readiness["tempo"] = 200
            assert (await (await client.get("/api/workbench")).json())["tempo_available"] is True
            await server.close()
            assert await (await client.get("/api/workbench")).json() == {
                "control_enabled": False, "grafana_url": None, "grafana_available": False, "tempo_available": False,
            }
            assert (await client.get("/api/runs")).status == 200


async def test_missing_build_keeps_formal_api_available(tmp_path, monkeypatch):
    monkeypatch.setattr(workbench, 'ASSETS', tmp_path / 'not-built')
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        response = await client.get('/')
        assert response.status == 503 and 'not built' in await response.text()
        assert (await client.get('/health')).status == 200
        assert (await client.get('/api/runs')).status == 200


async def test_benchmark_portal_serves_the_landscape_and_service_links(tmp_path, assets, monkeypatch):
    monkeypatch.setattr(workbench.BenchmarkHub, 'destination', lambda self, service, **kw: (
        kw['home'] if service == self.service and kw['own_ready'] else None
    ))
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        response = await client.get('/benchmarks')
        assert response.status == 200
        assert response.headers['Cache-Control'] == 'no-store'
        page = await response.text()
        assert '推理性能测试' in page and 'Agent 效果评测' in page
        assert '<canvas data-valley-weather>' in page
        assert '<script src="/benchmarks/assets/benchmark-valley.js" defer></script>' in page
        assert '暂停背景动画' not in page

        script = await client.get('/benchmarks/assets/benchmark-valley.js')
        assert script.status == 200 and script.content_type == 'application/javascript'
        assert script.headers['Cache-Control'] == 'no-store'
        assert 'prefers-reduced-motion' in await script.text()

        import re
        fonts = set(re.findall(r'/benchmarks/assets/[A-Za-z0-9_.-]+\.woff2', page))
        assert len(fonts) == 3
        for path in fonts:
            font = await client.get(path)
            assert font.status == 200
            assert font.content_type == 'font/woff2'
            assert (await font.read()).startswith(b'wOF2')
        for path in ('/benchmarks/assets/missing.js', '/benchmarks/assets/hub.py',
                     '/benchmarks/assets/%2e%2e%2fhub.py', '/benchmarks/landscape.js',
                     '/benchmarks/open/unknown'):
            assert (await client.get(path)).status == 404

        own = await client.get('/benchmarks/open/perf-benchmark', allow_redirects=False)
        assert own.status == 302 and own.headers['Location'] == '/'
        peer = await client.get('/benchmarks/open/eval-benchmark')
        assert peer.status == 404
        assert '请检查 eval-benchmark 服务是否启动' in await peer.text()


async def test_benchmark_hub_stays_available_without_workbench_build(tmp_path, monkeypatch):
    monkeypatch.setattr(workbench, 'ASSETS', tmp_path / 'not-built')
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        assert (await client.get('/benchmarks')).status == 200
        assert (await client.get('/benchmarks/assets/benchmark-valley.js')).status == 200
        assert (await client.head('/benchmarks/health')).status == 503
        own = await client.get('/benchmarks/open/perf-benchmark', allow_redirects=False)
        assert own.status == 404
        assert '请检查 perf-benchmark 服务是否启动' in await own.text()


async def test_benchmark_health_identifies_ready_perf_service(tmp_path, assets):
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        response = await client.head('/benchmarks/health')
        assert response.status == 204
        assert response.headers['X-Benchmark-Service'] == 'perf-benchmark'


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
        capture = asyncio.get_running_loop().create_future()
        capture.set_result(None)
        control.jobs[name] = {'process': Process(), 'config': name + '.yaml', 'sqlite': name,
                              'capture': capture, 'log': str(tmp_path / (name + '.log')),
                              'diagnostic_state': 'complete', 'diagnostic_error': None,
                              'diagnostic_truncated': False, 'diagnostic_omitted_lines': 0}
    def reader(path):
        if path == 'broken':
            raise sqlite3.DatabaseError('not a database')
        return SimpleNamespace(run_ids=lambda: ['formal-run-id'])
    monkeypatch.setattr(app[SERVICE].catalog.plugin, 'open_reader', reader)
    app[SERVICE].catalog.locations = {'formal-run-id': ['valid']}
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


async def test_control_start_keeps_process_handle_until_run_id_and_cleans_up(tmp_path, monkeypatch):
    import perf_benchmark.app.control as module
    from perf_benchmark.app.control import CONTROL

    class Process:
        returncode = None
        signal = None
        def __init__(self):
            self.stdout = asyncio.StreamReader()
            self.stdout.feed_eof()
        def send_signal(self, sig): self.signal = sig
        async def wait(self): return 0

    processes, commands = [], []
    async def spawn(*args, **kwargs):
        commands.append((args, kwargs))
        process = Process()
        processes.append(process)
        return process
    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    config, results = tmp_path / 'configs', tmp_path / 'results'
    config.mkdir()
    results.mkdir()
    (config / 'nested').mkdir()
    (config / 'nested' / 'other.yml').write_text('name: other\n')
    (config / 'notes.txt').write_text('not a run\n')
    (config / 'run.yaml').write_text('pipeline:\n  saver:\n    settings:\n      path: /tmp/original.sqlite\n')
    app = create_app(results, config_root=config)
    assert app[CONTROL].limit == 8
    async with TestClient(TestServer(app)) as client:
        meta = await client.get('/api/workbench')
        assert (await meta.json())['control_enabled'] is True
        listed = await client.get('/api/control/configs')
        assert await listed.json() == {'configs': ['nested/other.yml', 'run.yaml']}
        plain = await client.post('/api/control/start', data=b'config=run.yaml',
                                  headers={'Content-Type': 'text/plain'})
        assert plain.status == 415
        missing = await client.post('/api/control/start', json={'config': 'missing.yaml'})
        assert missing.status == 400 and 'existing YAML' in await missing.text()
        base = client.make_url('/')
        started = await client.post('/api/control/start', json={'config': 'run.yaml'},
                                    headers={'Origin': f'{base.scheme}://{base.host}:{base.port}'})
        assert started.status == 200
        body = await started.json()
        assert set(body) == {'id'}
        handle = body['id']
        jobs = (await (await client.get('/api/control/jobs')).json())['jobs']
        database = str(results.resolve() / (handle + '.sqlite'))
        assert [{key: value for key, value in job.items() if key != 'diagnostics'} for job in jobs] == [
            {'id': handle, 'config': 'run.yaml', 'sqlite': database,
             'process_state': 'running', 'exit_code': None, 'run_id': None}]
        assert jobs[0]['diagnostics']['tail'] == ''
        assert processes[0].signal is None and processes[0].returncode is None
        command, options = commands[0]
        assert command == (sys.executable, '-m', 'perf_benchmark', 'run',
                           str((config / 'run.yaml').resolve()), '--output-database', database)
        assert 'original.sqlite' not in ' '.join(command)
        assert options['stdout'] is module.asyncio.subprocess.PIPE
        assert options['stderr'] is module.asyncio.subprocess.STDOUT
        for _ in range(7):
            assert (await client.post('/api/control/start', json={'config': 'run.yaml'})).status == 200
        full = await client.post('/api/control/start', json={'config': 'run.yaml'})
        assert full.status == 429 and 'limit' in await full.text()
        assert len(processes) == 8
        replacement = create_app(results, config_root=config)
        assert replacement[CONTROL].jobs == {} and replacement[CONTROL].limit == 8
    assert all(process.signal == signal.SIGINT for process in processes)


def test_missing_or_invalid_config_root_names_the_reason(tmp_path):
    missing = tmp_path / 'absent'
    with pytest.raises(ValueError, match='config root does not exist'):
        create_app(tmp_path, config_root=missing)
    config = tmp_path / 'not-a-directory.yaml'
    config.write_text('name: x\n')
    with pytest.raises(ValueError, match='config root is not a directory'):
        create_app(tmp_path, config_root=config)


async def test_unreadable_config_root_and_readonly_result_root_do_not_start(tmp_path, monkeypatch):
    import os
    import perf_benchmark.app.control as module
    from perf_benchmark.app.control import CONTROL

    config, results = tmp_path / 'configs', tmp_path / 'results'
    config.mkdir()
    results.mkdir()
    (config / 'run.yaml').write_text('name: run\n')
    app = create_app(results, config_root=config)
    spawned = []

    async def spawn(*args, **kwargs):
        spawned.append(args)
        raise AssertionError('refused start must not exec')

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    real_open = os.open

    def readonly_open(path, flags, mode=0o777):
        if '.perf-benchmark-write-' in str(path):
            raise PermissionError(13, 'Read-only file system', str(path))
        return real_open(path, flags, mode)

    monkeypatch.setattr(module.os, 'open', readonly_open)

    def unreadable_tree(*_args, **_kwargs):
        raise PermissionError('config')

    async with TestClient(TestServer(app)) as client:
        monkeypatch.setattr(type(app[CONTROL].config_root), 'rglob', unreadable_tree)
        unreadable = await client.get('/api/control/configs')
        assert unreadable.status == 400 and await unreadable.text() == 'config root is not readable'
        started = await client.post('/api/control/start', json={'config': 'run.yaml'})
        assert started.status == 400 and await started.text() == 'result root is not writable'
        assert spawned == []
        assert (await (await client.get('/api/control/jobs')).json())['jobs'] == []


async def test_cannot_execute_cli_does_not_record_a_handle(tmp_path, monkeypatch):
    import perf_benchmark.app.control as module
    from perf_benchmark.app.control import CONTROL

    config, results = tmp_path / 'configs', tmp_path / 'results'
    config.mkdir()
    results.mkdir()
    (config / 'run.yaml').write_text('name: run\n')

    async def missing(*args, **kwargs):
        raise FileNotFoundError(2, 'No such file or directory', args[0] if args else 'python')

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', missing)
    app = create_app(results, config_root=config)
    async with TestClient(TestServer(app)) as client:
        started = await client.post('/api/control/start', json={'config': 'run.yaml'})
        assert started.status == 400 and await started.text() == 'cannot execute perf-benchmark CLI'
        assert app[CONTROL].jobs == {}
        assert (await (await client.get('/api/control/jobs')).json())['jobs'] == []


def test_release_static_assets_are_declared():
    import tomllib
    settings = tomllib.loads((Path(__file__).parents[2] / 'pyproject.toml').read_text())
    assert 'perf_benchmark/app/workbench/**/*' in settings['tool']['maturin']['include']
