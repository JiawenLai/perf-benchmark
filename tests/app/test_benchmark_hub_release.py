"""Reject release inputs whose bytes no longer match the recorded artifacts."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


CHECK = Path(__file__).parents[2] / 'scripts/check-benchmark-hub.py'


@pytest.fixture
def release_project(tmp_path):
    filename = 'benchmark_hub-0.1.0-py3-none-any.whl'
    relative = f'.build/benchmark-hub/{filename}'
    wheel = tmp_path / relative
    wheel.parent.mkdir(parents=True)
    wheel.write_bytes(b'original shared release input')
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    manifest = {'version': '0.1.0', 'wheel': filename, 'sha256': digest}
    wheel.with_name('manifest.json').write_text(json.dumps(manifest))
    (tmp_path / 'pyproject.toml').write_text(
        '[project]\ndependencies = ["benchmark-hub==0.1.0"]\n'
        f'[tool.uv.sources]\nbenchmark-hub = {{ path = "{relative}" }}\n'
    )
    (tmp_path / 'uv.lock').write_text(
        '[[package]]\nname = "benchmark-hub"\nversion = "0.1.0"\n'
        f'source = {{ path = "{relative}" }}\n'
        f'wheels = [{{filename = "{filename}", hash = "sha256:{digest}"}}]\n'
    )
    return tmp_path, wheel


def run_check(project):
    return subprocess.run(
        [sys.executable, str(CHECK), '--project', str(project)],
        capture_output=True, text=True, check=False,
    )


def test_release_input_matches_manifest_and_lock(release_project):
    project, _ = release_project
    result = run_check(project)
    assert result.returncode == 0, result.stderr


def test_changed_wheel_is_refused_before_build(release_project):
    project, wheel = release_project
    wheel.write_bytes(wheel.read_bytes() + b'changed zip comment')
    result = run_check(project)
    assert result.returncode == 2
    assert 'manifest SHA-256' in result.stderr


def test_restaged_wheel_requires_lock_refresh(release_project):
    project, wheel = release_project
    wheel.write_bytes(b'new shared release input')
    manifest_path = wheel.with_name('manifest.json')
    manifest = json.loads(manifest_path.read_text())
    manifest['sha256'] = hashlib.sha256(wheel.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    result = run_check(project)
    assert result.returncode == 2
    assert 'uv.lock SHA-256' in result.stderr


@pytest.mark.parametrize('arguments', [
    ['-orelease'], ['-o', 'release'], ['--out-dir=release'], ['--out-dir', 'release'],
])
def test_release_copies_shared_wheel_to_uv_output_directory(release_project, arguments):
    project, wheel = release_project
    scripts = project / 'scripts'
    scripts.mkdir()
    for name in ('build-release.sh', 'check-benchmark-hub.py'):
        shutil.copy2(CHECK.with_name(name), scripts / name)
    (project / 'frontend').mkdir()
    index = project / 'perf_benchmark/app/workbench/index.html'
    index.parent.mkdir(parents=True)
    index.write_text('<html></html>')
    fake_bin = project / 'bin'
    fake_bin.mkdir()
    (fake_bin / 'npm').write_text('#!/bin/sh\nexit 0\n')
    (fake_bin / 'uv').write_text('''#!/usr/bin/env python3
from pathlib import Path
import sys
if sys.argv[1] == 'build':
    arguments = iter(sys.argv[2:])
    output = 'dist'
    for argument in arguments:
        if argument in ('-o', '--out-dir'):
            output = next(arguments)
        elif argument.startswith('--out-dir='):
            output = argument.split('=', 1)[1]
        elif argument.startswith('-o'):
            output = argument[2:]
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'perf_benchmark-test.whl').write_bytes(b'perf release')
''')
    for name in ('npm', 'uv'):
        (fake_bin / name).chmod(0o755)
    result = subprocess.run(
        ['sh', str(scripts / 'build-release.sh'), *arguments], capture_output=True, text=True,
        env={**os.environ, 'PATH': f'{fake_bin}{os.pathsep}{os.environ["PATH"]}'},
    )
    assert result.returncode == 0, result.stderr
    output = project / 'release'
    assert (output / 'perf_benchmark-test.whl').is_file()
    assert (output / wheel.name).read_bytes() == wheel.read_bytes()
    assert (output / 'benchmark-hub-manifest.json').read_bytes() == wheel.with_name('manifest.json').read_bytes()
    assert not (project / 'dist' / wheel.name).exists()
