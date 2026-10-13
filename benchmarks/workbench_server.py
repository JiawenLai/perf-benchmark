"""Read-only real HTTP/browser validation over the already-frozen results."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from aiohttp import web

from benchmarks.query_reader_optimization import inventory
from perf_benchmark.app.results import create_app


def control_fixture(port):
    """An actual CLI child with a local waiting model; outside frozen results."""
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace

    temporary = TemporaryDirectory(prefix='workbench-control-browser-')
    root = Path(temporary.name)
    tokenizer = Tokenizer(WordLevel({'[UNK]': 0}, unk_token='[UNK]'))
    tokenizer.pre_tokenizer = Whitespace()
    tokenizer_root = root / 'tokenizer'
    tokenizer_root.mkdir()
    tokenizer.save(str(tokenizer_root / 'tokenizer.json'))
    (tokenizer_root / 'tokenizer_config.json').write_text(json.dumps({
        'tokenizer_class': 'PreTrainedTokenizerFast', 'unk_token': '[UNK]',
    }))
    source = root / 'input.jsonl'
    source.write_text(json.dumps({'id': 'one', 'question': 'hello', 'chatgpt_answers': ['ok'], 'human_answers': []})+'\n')
    configs, results = root / 'configs', root / 'results'
    configs.mkdir()
    results.mkdir()
    config = {'name': 'browser-control-fixture', 'logging': {'level': 'WARNING'},
              'observation': {'enabled': False}, 'pipeline': {
        'loader': {'plugin': 'hf-datasets', 'settings': {'dataset': 'json', 'data_files': [str(source)], 'split': 'train'}},
        'normalization': {'plugin': 'openqa', 'settings': {'tokenizer_path': str(root / 'tokenizer')}},
        'selector': {'plugin': 'all', 'settings': {}},
        'executor': {'plugin': 'openai-chat', 'settings': {'base_url': f'http://127.0.0.1:{port}/control-test', 'model': 'fixture', 'stream': False, 'max_tokens': 8}},
        'scheduler': {'plugin': 'single-turn-closed-loop', 'settings': {'max_concurrency': 1, 'stop': {'session_count': 1}, 'on_exhausted': 'error'}},
        'metrics': {'plugin': 'standard', 'settings': {}},
        'saver': {'plugin': 'sqlite', 'settings': {'path': str(results / 'unused.sqlite')}},
        'exporter': {}}}
    (configs / 'run.yaml').write_text(yaml.safe_dump(config))
    app = create_app(results, config_root=configs)
    received, release = asyncio.Event(), asyncio.Event()
    async def completion(request):
        received.set()
        await release.wait()
        return web.json_response({'choices': [{'message': {'content': 'ok'}}],
                                  'usage': {'prompt_tokens': 10, 'completion_tokens': 1}})
    async def state(request):
        return web.json_response({'received': received.is_set()})
    async def shutdown(app):
        release.set()
    async def cleanup(app):
        temporary.cleanup()
    app.router.add_post('/v1/chat/completions', completion)
    app.router.add_get('/fixture-state', state)
    app.on_shutdown.append(shutdown)
    app.on_cleanup.append(cleanup)
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('/tmp/perf-query-optimization-20261012'))
    parser.add_argument('--port', type=int, default=8089)
    args = parser.parse_args()
    assert inventory(args.root) == json.loads((args.root / 'frozen-inventory.json').read_text())
    app = create_app(args.root, grafana_url=os.environ.get('GRAFANA_TEST_URL', 'http://127.0.0.1:3000'))
    app.add_subapp('/tools/', create_app(args.root))
    app.add_subapp('/control-test/', control_fixture(args.port))
    web.run_app(app, host='127.0.0.1', port=args.port, access_log=None, handler_cancellation=True)
