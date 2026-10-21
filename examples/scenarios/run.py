"""Run one scenario with an owned mock process, or an explicitly configured real server."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

import uvloop

from perf_benchmark.app.config import load_config
from perf_benchmark.app.evidence import apply_gpu_count
from perf_benchmark.pipeline.coordinator import Coordinator

HERE = Path(__file__).resolve().parent
FIXTURE_TOKENIZER = HERE / 'fixtures' / 'tokenizer'


def apply_smoke(stages):
    settings = stages['scheduler']['settings']
    settings['stop'] = {'session_count': 8} if 'sweep' in settings else {'duration_s': 3}
    if stages['normalization']['plugin'] == 'openai-messages':
        stages['loader']['settings']['data_files'] = str(HERE / 'data/swe-smoke.jsonl')


def use_mock_tokenizer(stages):
    """Mock runs count tokens with the committed fixture, not a downloaded model tokenizer."""
    if not FIXTURE_TOKENIZER.is_dir():
        raise RuntimeError(f'mock tokenizer fixture is missing: {FIXTURE_TOKENIZER}')
    stages['normalization']['settings']['tokenizer_path'] = str(FIXTURE_TOKENIZER)


def allocate_result_directory(scenario, results_dir):
    output = (HERE / 'debug' if results_dir is None else Path(results_dir)).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f'{scenario}-', dir=output))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', choices=[p.stem for p in sorted(HERE.glob('*.yaml'))])
    parser.add_argument('--real', action='store_true', help='Use the endpoint and tokenizer in YAML; do not start mock')
    parser.add_argument('--smoke', action='store_true', help='8 Sessions/sweep point or 3 seconds/Trial; synthetic SWE')
    parser.add_argument('--stack', action='store_true', help='Keep YAML OTLP endpoint for Alloy/Tempo')
    parser.add_argument('--fail-every', type=int, default=0, help='Mock: return HTTP 503 every N requests')
    parser.add_argument('--results-dir', type=Path, help='Directory for this run database; default examples/scenarios/debug')
    args = parser.parse_args()
    if args.fail_every < 0 or (args.real and args.fail_every):
        parser.error('--fail-every must be nonnegative and requires mock mode')
    config, base = load_config(HERE / f'{args.scenario}.yaml')
    apply_gpu_count(config)
    stages = config['pipeline']
    if args.smoke:
        apply_smoke(stages)
    if not args.real:
        use_mock_tokenizer(stages)
    directory = allocate_result_directory(args.scenario, args.results_dir)
    stages['saver']['settings']['path'] = str(directory / 'run.db')
    mock = None
    try:
        if not args.real:
            # Refuse to reuse an unrelated listener. The mock always belongs to this invocation.
            import socket
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(('127.0.0.1', 18080))
            mock = subprocess.Popen([
                sys.executable, str(HERE / 'mock_server.py'), '--fail-every', str(args.fail_every),
            ], stdout=subprocess.DEVNULL)
            for _ in range(100):
                if mock.poll() is not None:
                    raise RuntimeError('mock server exited during startup')
                try:
                    with urlopen('http://127.0.0.1:18080/health', timeout=0.2) as response:
                        if json.load(response).get('service') == 'scenario-mock':
                            break
                except (URLError, TimeoutError):
                    time.sleep(0.05)
            else:
                raise RuntimeError('mock server did not become ready')
            stages['executor']['settings'].update(base_url='http://127.0.0.1:18080', model='mock-model')
            if not args.stack:
                config['observation']['otlp_endpoint'] = 'http://127.0.0.1:18080/v1/traces'
        tokenizer = 'configured' if args.real else 'fixture'
        print(
            f"mode={'real' if args.real else 'mock'} smoke={args.smoke} "
            f"tokenizer={tokenizer} database={directory / 'run.db'}",
            flush=True,
        )
        run = uvloop.run(Coordinator().execute(config, base_dir=base))
        print(json.dumps({'run_id': run.id, 'status': run.status, 'database': str(directory / 'run.db')}))
        return 0 if run.status == 'succeeded' else 1
    finally:
        if mock is not None:
            mock.terminate()
            try:
                mock.wait(timeout=5)
            except subprocess.TimeoutExpired:
                mock.kill()
                mock.wait()


if __name__ == '__main__':
    raise SystemExit(main())
