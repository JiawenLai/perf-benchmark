"""Real CLI child control against a local HTTP fixture, not model capacity evidence."""
import asyncio
import json
import os
import threading
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import yaml
import pytest

from perf_benchmark.app.results import create_app


def test_diagnostics_preserve_traceback_structure_with_windows_crlf():
    import perf_benchmark.app.control as module

    safe, omitted = module._safe_diagnostic_line(b'Traceback (most recent call last):\r')
    assert safe == b'Traceback (most recent call last):\n' and omitted is False
    source = Path(module.__file__)
    safe, omitted = module._safe_diagnostic_line(
        f'  File "{source}", line 1, in PRIVATE_FUNCTION\r'.encode()
    )
    assert safe == b'  File "perf_benchmark/app/control.py", line 1\n' and omitted is False


def test_diagnostics_show_recognized_tokenizer_error_without_raw_output():
    from perf_benchmark.app.control import _safe_diagnostic_line
    from perf_benchmark.app.redaction import DIAGNOSTIC_CAUSES

    cause = "Couldn't instantiate the backend tokenizer from one of:"
    job = {}
    safe, _ = _safe_diagnostic_line(f"ValueError: {cause}".encode(), job)
    assert job["diagnostic_cause"] == cause
    assert safe.decode() == f"ValueError: {DIAGNOSTIC_CAUSES[cause]}\n"
    safe, _ = _safe_diagnostic_line(b"ValueError: PRIVATE_SOURCE")
    assert safe == b"ValueError: [message omitted]\n"


@pytest.mark.parametrize('action', ['jobs', 'evict', 'close'])
async def test_exited_cli_with_inherited_stdout_does_not_block_control(tmp_path, monkeypatch, action):
    import os
    import signal
    import sys
    import perf_benchmark.app.control as module

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    descendant_file = tmp_path / 'descendant.pid'
    original = asyncio.create_subprocess_exec
    count = 0

    async def spawn(*_args, **options):
        nonlocal count
        count += 1
        script = ('import subprocess,sys; from pathlib import Path; '
                  'child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); '
                  f'Path({str(descendant_file)!r}).write_text(str(child.pid)); '
                  'print("RuntimeError: parent finished", flush=True)' if count == 1 else
                  'print("RuntimeError: next job finished", flush=True)')
        return await original(sys.executable, '-c', script, **options)

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    monkeypatch.setattr(module, '_DIAGNOSTIC_DRAIN_SECONDS', .05, raising=False)
    monkeypatch.setattr(module, '_DIAGNOSTIC_POLL_SECONDS', .01, raising=False)
    app = create_app(tmp_path, config_root=tmp_path)
    async with TestClient(TestServer(app)) as client:
        control = app[module.CONTROL]
        control.limit = 1
        try:
            first = await control.start('run.yaml')
            job = control.jobs[first]
            for _ in range(500):
                if job['process'].returncode is not None:
                    break
                await asyncio.sleep(.01)
            assert job['process'].returncode == 0 and descendant_file.exists()
            if action == 'jobs':
                response = await asyncio.wait_for(client.get('/api/control/jobs'), 3)
                result = (await response.json())['jobs'][0]
                assert result['process_state'] == 'exited' and result['exit_code'] == 0
                assert result['diagnostics']['state'] == 'failed'
            elif action == 'evict':
                second = await asyncio.wait_for(control.start('run.yaml'), 3)
                assert first not in control.jobs and second in control.jobs
            else:
                await asyncio.wait_for(control.close(), 3)
                assert control.jobs == {}
            assert job['diagnostic_state'] == 'failed'
            assert job['diagnostic_error'] == 'DiagnosticDrainTimeout'
            # Closing our diagnostic pipe must not kill a process we do not own.
            os.kill(int(descendant_file.read_text()), 0)
        finally:
            if descendant_file.exists():
                try:
                    os.kill(int(descendant_file.read_text()), signal.SIGTERM)
                except ProcessLookupError:
                    pass


@pytest.mark.parametrize('failure', [OSError('filename too long'), PermissionError('denied'),
                                    ValueError('invalid path'), RuntimeError('symlink loop')])
def test_diagnostic_logger_path_failure_is_omitted_without_stopping_capture(monkeypatch, failure):
    from perf_benchmark.app.control import _safe_diagnostic_line

    original = Path.is_file

    def unreadable(path):
        if path.name == 'unreadable_logger.py':
            raise failure
        return original(path)

    monkeypatch.setattr(Path, 'is_file', unreadable)
    safe, omitted = _safe_diagnostic_line(b'2026-11-02 10:00:00,001 ERROR perf_benchmark.unreadable_logger PRIVATE_SOURCE')
    assert safe == b'2026-11-02 10:00:00,001 ERROR [logger omitted] [message omitted]\n'
    assert omitted is True


async def test_control_keeps_diagnostics_when_cli_fails_before_saver(tmp_path):
    """Discarding child stderr must not leave an exited job without an explanation."""
    from perf_benchmark.app.control import CONTROL

    config_root, result_root = tmp_path / 'configs', tmp_path / 'results'
    config_root.mkdir()
    result_root.mkdir()
    # Launch preview accepts this shape; execute_config fails before creating a Run.
    (config_root / 'broken.yaml').write_text('name: early-failure\npipeline: {}\napplication: []\n')
    app = create_app(result_root, config_root=config_root)
    async with TestClient(TestServer(app)) as client:
        assert (await client.get('/api/control/config?name=broken.yaml')).status == 200
        started = await client.post('/api/control/start', json={'config': 'broken.yaml'})
        handle = (await started.json())['id']
        await asyncio.wait_for(app[CONTROL].jobs[handle]['process'].wait(), 30)
        await asyncio.wait_for(app[CONTROL].jobs[handle]['capture'], 10)
        jobs = (await (await client.get('/api/control/jobs')).json())['jobs']
        assert jobs[0]['process_state'] == 'exited' and jobs[0]['exit_code'] == 1
        assert jobs[0]['run_id'] == handle
        listed = (await (await client.get('/api/runs?status=failed')).json())['items'][0]
        detail = (await (await client.get('/api/runs/' + handle)).json())['items'][0]
        assert 'AttributeError' in listed['failure_reason'] == detail['failure_reason']
        assert "'list' object" not in listed['failure_reason']
        diagnostic = jobs[0]['diagnostics']
        assert diagnostic['state'] == 'complete'
        assert 'AttributeError' in diagnostic['tail']
        assert 'perf_benchmark/app/main.py' in diagnostic['tail']
        assert "'list' object" not in diagnostic['tail']
        log = result_root / 'runs' / handle / 'task.log'
        assert 'AttributeError' in log.read_text()
        retained = log.read_text()
        log.write_text('[unstructured diagnostic omitted]\n' * 150 + retained)
        url = f'/api/runs/{handle}/task.log'
        preview = await client.get(url + '?preview=tail')
        assert preview.headers['Cache-Control'] == 'no-store'
        data = await preview.json()
        assert data['tail_truncated'] is True
        assert len(data['tail'].encode()) <= 4096
        assert data['tail'].endswith(retained)
        assert data['tail'].splitlines()[0] == '[unstructured diagnostic omitted]'
        download = await client.get(url)
        assert download.headers['Content-Disposition'] == 'attachment; filename="task.log"'
        assert await download.text() == log.read_text()
        if os.name == 'posix':
            assert log.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(("source", "reason"), [
    ("- SECRET_CONFIG_VALUE\n", "场景 YAML 顶层必须是对象"),
    ("pipeline: {}\n", "读取配置时找不到 normalization 字段"),
])
async def test_managed_cli_validation_reports_invalid_configuration(tmp_path, source, reason):
    from perf_benchmark.app.control import CONTROL

    configs, results = tmp_path / 'configs', tmp_path / 'results'
    configs.mkdir()
    results.mkdir()
    (configs / 'missing.yaml').write_text(source)
    app = create_app(results, config_root=configs)
    async with TestClient(TestServer(app)) as client:
        started = await client.post('/api/control/start', json={'config': 'missing.yaml'})
        handle = (await started.json())['id']
        await asyncio.wait_for(app[CONTROL].jobs[handle]['capture'], 30)
        detail = (await (await client.get('/api/runs/' + handle)).json())['items'][0]
        listed = (await (await client.get('/api/runs?status=failed')).json())['items'][0]
        assert reason in listed['failure_reason'] == detail['failure_reason']
        assert 'SECRET_CONFIG_VALUE' not in str([listed, detail])


async def test_control_diagnostics_suppress_secrets_bodies_and_oversized_lines(tmp_path, monkeypatch):
    from perf_benchmark.app.control import CONTROL
    import perf_benchmark.app.control as module
    import sys

    config_root, result_root = tmp_path / 'configs', tmp_path / 'results'
    config_root.mkdir()
    result_root.mkdir()
    monkeypatch.setenv('CONTROL_TEST_API_KEY', 'opaque-env-secret')
    (config_root / 'run.yaml').write_text('pipeline:\n  executor:\n    settings:\n      api_keys: [{env: CONTROL_TEST_API_KEY}]\n      extra_headers: {X-Client-Key: opaque-config-secret}\n')
    original = asyncio.create_subprocess_exec
    script = ('import sys,json; print("worker ready", flush=True); '
              'print("Authorization: Bearer secret-bearer", file=sys.stderr); '
              'print("failure opaque-config-secret", file=sys.stderr); '
              'print("failure opaque-env-secret", file=sys.stderr); '
              'print(\'{"messages":[{"role":"user","content":"PRIVATE_REQUEST_BODY"}]}\'); '
              'print(\'ValueError: malformed row {"text":"PRIVATE_DATASET_TEXT"}\'); '
              'print("RuntimeError: PRIVATE_RESPONSE_BODY"); '
              'print("API-key: opaque-runtime-credential"); '
              'print(\'{"instruction":"PRIVATE_INSTRUCTION","output":"PRIVATE_OUTPUT"}\'); '
              'print(json.dumps({"output":"PRIVATE_MULTI_LINE"}, indent=2)); '
              'print("PRIVATE_CONTINUATION_LINE"); '
              'print("2026-11-02 10:00:00,001 ERROR perf_benchmark.coordinator PRIVATE_LOG_MESSAGE"); '
              'print("2026-11-02 10:00:00,002 ERROR perf_benchmark.PRIVATE_LOGGER PRIVATE_LOG_MESSAGE"); '
              'print("Z" * 100000, flush=True); print("RuntimeError: loader failed safely", file=sys.stderr)')

    async def spawn(*_args, **options):
        return await original(sys.executable, '-c', script, **options)

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    app = create_app(result_root, config_root=config_root)
    async with TestClient(TestServer(app)) as client:
        handle = (await (await client.post('/api/control/start', json={'config': 'run.yaml'})).json())['id']
        await asyncio.wait_for(app[CONTROL].jobs[handle]['process'].wait(), 10)
        job = (await (await client.get('/api/control/jobs')).json())['jobs'][0]
        text = (result_root / 'runs' / handle / 'task.log').read_text()
        assert 'RuntimeError' in text and 'ValueError' in text
        assert 'worker ready' not in text and 'loader failed safely' not in text
        assert 'opaque-config-secret' not in text and 'secret-bearer' not in text
        assert 'opaque-env-secret' not in text
        assert 'PRIVATE_REQUEST_BODY' not in text and 'ZZZZZZZZZZ' not in text
        for private in ('PRIVATE_DATASET_TEXT', 'PRIVATE_RESPONSE_BODY', 'opaque-runtime-credential',
                        'PRIVATE_INSTRUCTION', 'PRIVATE_OUTPUT', 'PRIVATE_CONTINUATION_LINE'):
            assert private not in text
        assert 'PRIVATE_MULTI_LINE' not in text and 'PRIVATE_LOG_MESSAGE' not in text and 'PRIVATE_LOGGER' not in text
        assert '2026-11-02 10:00:00,001 ERROR perf_benchmark.coordinator [message omitted]' in text
        assert '[unstructured diagnostic omitted]' in text and '[oversized diagnostic line omitted]' in text
        assert job['diagnostics']['state'] == 'complete'
        assert len(job['diagnostics']['tail'].encode()) <= 4096


async def test_control_drains_diagnostics_on_eviction_and_close(tmp_path, monkeypatch):
    from perf_benchmark.app.control import RunControl
    import perf_benchmark.app.control as module
    import sys

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    original = asyncio.create_subprocess_exec
    count = 0

    async def spawn(*_args, **options):
        nonlocal count
        count += 1
        script = ('print("ValueError: first child finished", flush=True)' if count == 1 else
                  'import signal,time; signal.signal(signal.SIGINT, lambda *_: exit(0)); print("RuntimeError: second child ready", flush=True); time.sleep(30)')
        return await original(sys.executable, '-c', script, **options)

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    control = RunControl(tmp_path, tmp_path, limit=1)
    try:
        first = await control.start('run.yaml')
        await asyncio.wait_for(control.jobs[first]['process'].wait(), 10)
        second = await control.start('run.yaml')
        assert first not in control.jobs
        assert 'ValueError' in (tmp_path / 'runs' / first / 'task.log').read_text()
        for _ in range(100):
            path = tmp_path / 'runs' / second / 'task.log'
            if path.exists() and 'RuntimeError' in path.read_text():
                break
            await asyncio.sleep(.01)
    finally:
        await asyncio.wait_for(control.close(), 10)
    assert 'RuntimeError' in (tmp_path / 'runs' / second / 'task.log').read_text()
    assert control.jobs == {}


async def test_control_caps_each_job_log_and_still_drains_child(tmp_path, monkeypatch):
    from perf_benchmark.app.control import RunControl
    import perf_benchmark.app.control as module
    import sys

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    original = asyncio.create_subprocess_exec

    async def spawn(*_args, **options):
        return await original(sys.executable, '-c', 'for _ in range(50000): print("RuntimeError: private message")', **options)

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    control = RunControl(tmp_path, tmp_path)
    try:
        handle = await control.start('run.yaml')
        job = control.jobs[handle]
        await asyncio.wait_for(job['process'].wait(), 10)
        await asyncio.wait_for(job['capture'], 10)
        assert Path(job['log']).stat().st_size <= 1048576
        diagnostic = control.diagnostics(job)
        assert diagnostic['state'] == 'truncated' and diagnostic['log_truncated'] is True
        assert '[diagnostic log limit reached; remaining output omitted]' in diagnostic['tail']
        assert job['process'].returncode == 0
    finally:
        await control.close()


def _existing_log(runs, index):
    directory = runs / f"run-{index:032x}"
    directory.mkdir()
    return directory / 'task.log'


@pytest.mark.parametrize('budget', ['bytes', 'files'])
async def test_control_refuses_exhausted_log_directory_without_deleting_history(tmp_path, budget):
    from perf_benchmark.app.control import RunControl

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    logs = tmp_path / 'runs'
    logs.mkdir()
    if budget == 'bytes':
        with _existing_log(logs, 0).open('wb') as stream:
            stream.truncate(67108864)
    else:
        for index in range(512):
            _existing_log(logs, index).touch()
    before = {path.parent.name: path.stat().st_size for path in logs.glob('*/task.log')}
    control = RunControl(tmp_path, tmp_path)
    try:
        with pytest.raises(ValueError, match='diagnostic storage budget exhausted'):
            await control.start('run.yaml')
        assert control.jobs == {}
        assert {path.parent.name: path.stat().st_size for path in logs.glob('*/task.log')} == before
    finally:
        await control.close()


async def test_control_reserves_directory_budget_for_active_capture(tmp_path, monkeypatch):
    from perf_benchmark.app.control import RunControl
    import perf_benchmark.app.control as module
    import sys

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    logs = tmp_path / 'runs'
    logs.mkdir()
    with _existing_log(logs, 0).open('wb') as stream:
        stream.truncate(63 * 1024 * 1024)
    original = asyncio.create_subprocess_exec

    async def spawn(*_args, **options):
        return await original(sys.executable, '-c', 'import time; time.sleep(30)', **options)

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    control = RunControl(tmp_path, tmp_path)
    try:
        first = await control.start('run.yaml')
        with pytest.raises(ValueError, match='diagnostic storage budget exhausted'):
            await control.start('run.yaml')
        assert set(control.jobs) == {first} and control.jobs[first]['process'].returncode is None
        assert len(tuple(logs.glob('*/task.log'))) == 2
    finally:
        await control.close()


@pytest.mark.parametrize('phase', ['setup', 'spawn'])
async def test_control_cancelled_start_closes_unowned_diagnostics(tmp_path, monkeypatch, phase):
    from perf_benchmark.app.control import RunControl
    import perf_benchmark.app.control as module

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    control = RunControl(tmp_path, tmp_path)
    original_open = module._open_job_log
    opened, ready, release = [], threading.Event(), threading.Event()
    spawn_ready = asyncio.Event()

    def open_log(*args):
        result = original_open(*args)
        opened.append(result)
        ready.set()
        if phase == 'setup':
            assert release.wait(5)
        return result

    async def spawn(*_args, **_options):
        spawn_ready.set()
        await asyncio.Future()

    monkeypatch.setattr(module, '_open_job_log', open_log)
    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    start = asyncio.create_task(control.start('run.yaml'))
    try:
        if phase == 'setup':
            assert await asyncio.to_thread(ready.wait, 5)
        else:
            await asyncio.wait_for(spawn_ready.wait(), 5)
        start.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await start
        assert opened[0][1].closed
        assert control.jobs == {}
        assert not tuple((tmp_path / 'runs').glob('*/task.log'))
    finally:
        release.set()
        if not start.done():
            start.cancel()
        for path, stream in opened:
            stream.close()
            path.unlink(missing_ok=True)
        await control.close()


@pytest.mark.parametrize('phase', ['opening', 'cleanup'])
async def test_control_repeated_cancellation_waits_for_diagnostic_ownership_cleanup(tmp_path, monkeypatch, phase):
    from perf_benchmark.app.control import RunControl
    import perf_benchmark.app.control as module

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    control = RunControl(tmp_path, tmp_path)
    original_open = module._open_job_log
    opened = []
    opening_ready, opening_release = threading.Event(), threading.Event()
    closing_ready, closing_release = threading.Event(), threading.Event()
    spawn_ready = asyncio.Event()

    class Stream:
        def __init__(self, stream):
            self.stream = stream
        @property
        def closed(self):
            return self.stream.closed
        def close(self):
            if phase == 'cleanup':
                closing_ready.set()
                assert closing_release.wait(5)
            self.stream.close()

    def open_log(*args):
        path, stream = original_open(*args)
        result = path, Stream(stream)
        opened.append(result)
        opening_ready.set()
        if phase == 'opening':
            assert opening_release.wait(5)
        return result

    async def spawn(*_args, **_options):
        spawn_ready.set()
        await asyncio.Future()

    monkeypatch.setattr(module, '_open_job_log', open_log)
    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    start = asyncio.create_task(control.start('run.yaml'))
    try:
        if phase == 'opening':
            assert await asyncio.to_thread(opening_ready.wait, 5)
        else:
            await asyncio.wait_for(spawn_ready.wait(), 5)
        start.cancel()
        if phase == 'cleanup':
            assert await asyncio.to_thread(closing_ready.wait, 5)
        for _ in range(3):
            await asyncio.sleep(0)
            start.cancel()
        # Cancellation must remain pending until the worker/cleanup has returned.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(start), .02)
        opening_release.set()
        closing_release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(start, 5)
        assert opened[0][1].closed
        assert control.jobs == {} and not tuple((tmp_path / 'runs').glob('*/task.log'))
    finally:
        opening_release.set()
        closing_release.set()
        if not start.done():
            start.cancel()
            try:
                await asyncio.wait_for(start, 5)
            except asyncio.CancelledError:
                pass
        for path, stream in opened:
            stream.close()
            path.unlink(missing_ok=True)
        await control.close()


async def test_control_diagnostic_disk_failure_does_not_block_child_cleanup(tmp_path, monkeypatch):
    from perf_benchmark.app.control import RunControl
    import perf_benchmark.app.control as module
    import sys

    (tmp_path / 'run.yaml').write_text('pipeline: {}\n')
    original = asyncio.create_subprocess_exec

    async def spawn(*_args, **options):
        return await original(sys.executable, '-c', 'for _ in range(20000): print("worker diagnostic")', **options)

    def disk_full(*_args):
        raise OSError('disk full')

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    monkeypatch.setattr(module, '_write_diagnostics', disk_full)
    control = RunControl(tmp_path, tmp_path)
    try:
        handle = await control.start('run.yaml')
        job = control.jobs[handle]
        await asyncio.wait_for(job['process'].wait(), 10)
        await asyncio.wait_for(job['capture'], 10)
        assert job['process'].returncode == 0
        assert control.diagnostics(job)['state'] == 'failed'
        assert control.diagnostics(job)['error'] == 'OSError'
    finally:
        await asyncio.wait_for(control.close(), 10)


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
                assert run_id == handle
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


async def test_stop_repeated_through_another_controller_during_preparation(tmp_path, monkeypatch):
    """The child can consume a stop request without a process handle in the caller."""
    from perf_benchmark.app.control import RunControl
    from perf_benchmark.app.task_records import read_record
    import sys

    owner = RunControl(tmp_path, tmp_path)
    peer = RunControl(tmp_path, tmp_path)
    (tmp_path / "scenario.yaml").write_text("name: preparation")
    spawn = asyncio.create_subprocess_exec
    ready = tmp_path / "ready"
    script = (
        "import sys,time\nfrom pathlib import Path\n"
        "from perf_benchmark.app.main import _task_lease\n"
        "with _task_lease(sys.argv[1],sys.argv[2],Path(sys.argv[3])):\n"
        " Path(sys.argv[4]).touch()\n time.sleep(90)"
    )

    async def start(*args, **kwargs):
        return await spawn(sys.executable, "-c", script, args[args.index("--task-id") + 1],
                           args[args.index("--task-name") + 1], args[-1], str(ready), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    identifier = await owner.start("scenario.yaml")
    try:
        async with asyncio.timeout(15):
            while not ready.exists():
                await asyncio.sleep(.03)
        await asyncio.gather(peer.cancel(identifier), peer.cancel(identifier))
        await owner.jobs[identifier]["capture"]
        assert owner.jobs[identifier]["process"].returncode is not None
        assert read_record(tmp_path / "runs" / identifier)["status"] == "cancelled"
        await peer.cancel(identifier)
    finally:
        await owner.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
async def test_stop_forces_unresponsive_process_without_stopping_sibling(tmp_path, monkeypatch):
    import sys
    from perf_benchmark.app import task_stop
    from perf_benchmark.app.control import RunControl
    from perf_benchmark.app.task_records import read_record

    (tmp_path / "scenario.yaml").write_text("name: stuck")
    spawn = asyncio.create_subprocess_exec
    script = ("import signal,time,sys; from pathlib import Path; "
              "signal.signal(signal.SIGINT,signal.SIG_IGN); Path(sys.argv[1]).touch(); time.sleep(120)")

    async def start(*args, **kwargs):
        return await spawn(sys.executable, "-c", script, str(tmp_path / args[args.index("--task-id") + 1]), **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    monkeypatch.setattr(task_stop, "GRACE_SECONDS", .1)
    control = RunControl(tmp_path, tmp_path)
    first = await control.start("scenario.yaml")
    second = await control.start("scenario.yaml")
    try:
        async with asyncio.timeout(10):
            while not all((tmp_path / key).exists() for key in (first, second)):
                await asyncio.sleep(.03)
        await asyncio.wait_for(control.cancel(first), 5)
        assert control.jobs[first]["process"].returncode == -9
        assert read_record(tmp_path / "runs" / first)["status"] == "cancelled"
        assert control.jobs[second]["process"].returncode is None
    finally:
        await control.close()


@pytest.mark.skipif(os.name != "posix", reason="suspends a disposable benchmark child")
async def test_restarted_control_stops_suspended_managed_child(tmp_path, monkeypatch):
    import signal
    from perf_benchmark.app import task_stop
    from perf_benchmark.app.control import RunControl

    first = RunControl(tmp_path, tmp_path)
    peer = RunControl(tmp_path, tmp_path)
    (tmp_path / "scenario.yaml").write_text("name: suspended")
    monkeypatch.setattr(task_stop, "GRACE_SECONDS", .2)
    identifier = await first.start("scenario.yaml")
    process = first.jobs[identifier]["process"]
    try:
        os.kill(process.pid, signal.SIGSTOP)
        await asyncio.wait_for(peer.cancel(identifier), 8)
        assert process.returncode == -signal.SIGKILL
        assert json.loads((tmp_path / "runs" / identifier / "task.json").read_text())["status"] == "cancelled"
    finally:
        if process.returncode is None:
            process.kill()
        await first.close()
