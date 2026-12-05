"""Real HTTP/browser validation over explicit frozen results or fresh synthetic data."""

import argparse
import asyncio
import json
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml

from aiohttp import web

from benchmarks.query_reader_optimization import inventory
from perf_benchmark.app.results import create_app


def control_fixture(port, stack):
    """An actual CLI child with a local waiting model; outside frozen results."""
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace

    from perf_benchmark.app import workbench_presets

    root = Path(stack.enter_context(TemporaryDirectory(prefix='workbench-control-browser-'))).resolve()
    stack.enter_context(patch.object(workbench_presets, 'WORK', root))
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
        'scheduler': {'plugin': 'turn-closed-loop', 'settings': {'max_concurrency': 1, 'stop': {'session_count': 1}, 'on_exhausted': 'error'}},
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

    app.router.add_post('/v1/chat/completions', completion)
    app.router.add_get('/fixture-state', state)
    app.on_shutdown.append(shutdown)
    return app


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--root", type=Path, help="Existing performance dataset with frozen-inventory.json"
    )
    source.add_argument(
        "--browser-fixture", action="store_true", help="Generate temporary synthetic edges-64 data"
    )
    parser.add_argument("--port", type=int, default=8089)
    return parser.parse_args(argv)


def validate_frozen_root(root):
    assert inventory(root) == json.loads((root / "frozen-inventory.json").read_text())


def main():
    args = parse_args()
    with ExitStack() as stack:
        if args.browser_fixture:
            from benchmarks.workbench_fixture import (
                build_browser_fixture,
                browser_fixture_environment,
            )

            temporary = stack.enter_context(TemporaryDirectory(prefix="workbench-browser-fixture-"))
            root = Path(temporary) / "results"
            manifest = asyncio.run(build_browser_fixture(root))
            stack.enter_context(browser_fixture_environment(root))
            print(
                f"Synthetic browser fixture: {root / 'browser-fixture.json'} "
                f"({manifest['turns']} turns; not performance evidence)",
                flush=True,
            )
        else:
            root = args.root
            validate_frozen_root(root)
        app = create_app(
            root, grafana_url=os.environ.get("GRAFANA_TEST_URL", "http://127.0.0.1:3000")
        )
        app.add_subapp("/tools/", create_app(root))
        app.add_subapp("/control-test/", control_fixture(args.port, stack))
        web.run_app(
            app, host="127.0.0.1", port=args.port, access_log=None, handler_cancellation=True
        )


if __name__ == "__main__":
    main()
